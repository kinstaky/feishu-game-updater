import os
import sys

# Clear proxy env vars before importing lark_oapi to prevent SDK from using malformed URLs
_proxy_vars_to_clear = ['HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy']
for _var in _proxy_vars_to_clear:
    os.environ.pop(_var, None)
del _proxy_vars_to_clear, _var

import json
from dotenv import load_dotenv
from lark_oapi import Client
from lark_oapi.api.drive.v1 import *
from lark_oapi.api.docx.v1 import *
from lark_oapi.api.sheets.v3 import *
from lark_oapi.api.bitable.v1 import *
from lark_oapi.api.contact.v3 import *
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.styles import Style
from prompt_toolkit.shortcuts import print_formatted_text
from prompt_toolkit.formatted_text import FormattedText

# Load environment variables
load_dotenv()

# Global client and state
client = None
current_folder_token = ""  # Empty string = root directory
current_path = "/"  # Human-readable path


def create_client(app_id, app_secret):
    """Create a Lark/Feishu client."""
    return Client.builder() \
        .app_id(app_id) \
        .app_secret(app_secret) \
        .build()


def cmd_cd(args):
    """Change current directory."""
    global current_folder_token, current_path

    if not args:
        # cd with no args goes to root
        current_folder_token = ""
        current_path = "/"
        print(f"Changed to: {current_path}")
        return

    target = args[0]

    if target == "..":
        # Navigate to parent folder
        if current_folder_token == "":
            print("Already at root folder")
            return

        # Get parent folder info by listing and finding parent
        # Since API doesn't directly give parent, we need to find folder by token
        # For now, go back to root as safe default (parent of root is root)
        request = ListFileRequest.builder() \
            .folder_token(current_folder_token) \
            .page_size(1) \
            .build()
        response = client.drive.v1.file.list(request)

        if response.success() and response.data:
            # Find parent by looking up the folder
            # The folder's own token is in the path, we need to go up
            # For simplicity, go to root when going up from any folder
            current_folder_token = ""
            current_path = "/"
            print(f"Changed to: {current_path}")
        return

    # Navigate to a subfolder by name
    folder_name = target.rstrip('/')

    # List current folder to find the target folder
    request = ListFileRequest.builder() \
        .folder_token(current_folder_token) \
        .page_size(50) \
        .build()
    response = client.drive.v1.file.list(request)

    if not response.success():
        print(f"Error: {response.code} - {response.msg}")
        return

    data = response.data
    if not data or not data.files:
        print(f"No such folder: {folder_name}")
        return

    # Find the folder with matching name
    for item in data.files:
        if item.type == "folder" and item.name == folder_name:
            current_folder_token = item.token
            current_path = os.path.join(current_path, folder_name).replace("//", "/")
            if not current_path.endswith("/"):
                current_path += "/"
            print(f"Changed to: {current_path}")
            return

    print(f"No such folder: {folder_name}")


def cmd_ls(args):
    """List files and directories in current folder. Usage: ls [-l]"""
    global current_folder_token
    folder_token = current_folder_token  # Use current folder token
    files = []

    # Parse args for -l flag
    long_format = False
    for arg in args:
        if arg == "-l":
            long_format = True

    # Build request using high-level API
    request = ListFileRequest.builder() \
        .folder_token(folder_token) \
        .page_size(50) \
        .build()

    # Call API using high-level client
    response = client.drive.v1.file.list(request)

    if not response.success():
        print(f"API Error: {response.code} - {response.msg}")
        return

    data = response.data
    if data is None:
        print(f"No files found in {current_path}")
        return

    items = data.files or []
    files.extend(items)

    if not files:
        print(f"No files found in {current_path}")
        return

    # Sort: folders first, then by name
    folders = [f for f in files if f.type == "folder"]
    docs = [f for f in files if f.type != "folder"]
    folders.sort(key=lambda x: x.name.lower() if x.name else "")
    docs.sort(key=lambda x: x.name.lower() if x.name else "")

    print(f"\nContents of {current_path}:")
    if long_format:
        print("-" * 80)
    else:
        print("-" * 50)

    for item in folders:
        name = item.name or "Unnamed"
        token = item.token or "N/A"
        if long_format:
            print(f"  📁 {name}/  [token: {token}]")
        else:
            print(f"  📁 {name}/")

    for item in docs:
        name = item.name or "Unnamed"
        item_type = item.type or "unknown"
        icon = {"doc": "📄", "sheet": "📊", "bitable": "📋", "file": "📎"}.get(item_type, "📄")
        token = item.token or "N/A"
        if long_format:
            print(f"  {icon} {name} ({item_type})  [token: {token}]")
        else:
            print(f"  {icon} {name} ({item_type})")

    print(f"\nTotal: {len(folders)} folders, {len(docs)} files")


def cmd_mkdir(args):
    """Create a new directory."""
    global current_folder_token
    if len(args) < 1:
        print("Usage: mkdir <directory_name>")
        return

    folder_name = args[0]
    parent_token = current_folder_token

    # Build request using high-level API
    request = CreateFolderFileRequest.builder() \
        .request_body(CreateFolderFileRequestBody.builder()
            .name(folder_name)
            .folder_token(parent_token)
            .build()) \
        .build()

    # Call API using high-level client
    response = client.drive.v1.file.create_folder(request)

    if not response.success():
        print(f"✗ Failed to create folder: {folder_name}")
        print(f"API Error: {response.code} - {response.msg}")
        return

    data = response.data
    if data:
        print(f"✓ Created folder: {folder_name}")
        if data.token:
            print(f"  Token: {data.token}")
    else:
        print(f"✗ Failed to create folder: {folder_name}")


def cmd_new(args):
    """Create a new doc, sheet, or app."""
    global current_folder_token
    if len(args) < 2:
        print("Usage: new <type> <name>")
        print("  type: doc, sheet, or app")
        return

    doc_type = args[0].lower()
    name = args[1]

    if doc_type not in ["doc", "sheet", "app"]:
        print(f"Error: Invalid type '{doc_type}'. Must be doc, sheet, or app.")
        return

    folder_token = current_folder_token

    if doc_type == "doc":
        # Create document using docx.v1 API
        request = CreateDocumentRequest.builder() \
            .request_body(CreateDocumentRequestBody.builder()
                .title(name)
                .folder_token(folder_token)
                .build()) \
            .build()
        response = client.docx.v1.document.create(request)

    elif doc_type == "sheet":
        # Create spreadsheet using sheets.v3 API
        request = CreateSpreadsheetRequest.builder() \
            .request_body(Spreadsheet.builder()
                .title(name)
                .folder_token(folder_token)
                .build()) \
            .build()
        response = client.sheets.v3.spreadsheet.create(request)

    else:  # app (bitable)
        # Create bitable app using bitable.v1 API
        request = CreateAppRequest.builder() \
            .request_body(App.builder()
                .name(name)
                .folder_token(folder_token)
                .build()) \
            .build()
        response = client.bitable.v1.app.create(request)

    if not response.success():
        print(f"✗ Failed to create {doc_type}: {name}")
        print(f"API Error: {response.code} - {response.msg}")
        return

    data = response.data
    if data:
        print(f"✓ Created {doc_type}: {name}")
        # Different APIs return different fields
        url = getattr(data, 'url', None)
        token = getattr(data, 'document_token', None) or getattr(data, 'spreadsheet_token', None) or getattr(data, 'app_token', None) or getattr(data, 'token', None)
        if url:
            print(f"  URL: {url}")
        if token:
            print(f"  Token: {token}")
    else:
        print(f"✗ Failed to create {doc_type}: {name}")


def cmd_rm(args):
    """Remove file(s). Usage: rm [-r] [-f] <file_name_or_pattern>"""
    global current_folder_token

    if not args:
        print("Usage: rm [-r] [-f] <file_name_or_pattern>")
        print("  -r: Remove directories recursively (not yet implemented for contents)")
        print("  -f: Force remove without confirmation")
        return

    # Parse options
    recursive = False
    force = False
    names = []

    for arg in args:
        if arg == "-r":
            recursive = True
        elif arg == "-f":
            force = True
        elif not arg.startswith("-"):
            names.append(arg)

    if not names:
        print("Error: No file names provided")
        return

    for name in names:
        # Find file by name in current folder
        request = ListFileRequest.builder() \
            .folder_token(current_folder_token) \
            .page_size(50) \
            .build()
        response = client.drive.v1.file.list(request)

        if not response.success():
            print(f"✗ Error listing files: {response.code} - {response.msg}")
            continue

        data = response.data
        if not data or not data.files:
            print(f"✗ No such file: {name}")
            continue

        # Find matching file
        found = False
        for item in data.files:
            if item.name == name:
                found = True
                token = item.token
                item_type = item.type

                if item_type == "folder" and not recursive:
                    print(f"✗ Cannot remove '{name}': Is a directory (use -r)")
                    continue

                if not force:
                    confirm = input(f"Remove {item_type} '{name}'? [y/N] ")
                    if confirm.lower() != 'y':
                        print(f"  Skipped: {name}")
                        continue

                # Delete the file using drive.v1.file.delete API
                # Type mapping: doc -> docx, sheet -> sheet, bitable -> bitable
                delete_type_map = {
                    "doc": "docx",
                    "sheet": "sheet",
                    "bitable": "bitable",
                    "folder": "folder"
                }
                delete_type = delete_type_map.get(item_type, item_type)

                delete_request = DeleteFileRequest.builder() \
                    .file_token(token) \
                    .type(delete_type) \
                    .build()
                delete_response = client.drive.v1.file.delete(delete_request)

                if delete_response.success():
                    print(f"✓ Removed: {name}")
                else:
                    print(f"✗ Failed to remove '{name}': {delete_response.code} - {delete_response.msg}")
                break

        if not found:
            print(f"✗ No such file: {name}")


def cmd_rmdir(args):
    """Remove empty directory. Usage: rmdir <directory_name>"""
    global current_folder_token

    if not args:
        print("Usage: rmdir <directory_name>")
        return

    dir_name = args[0]

    # Find the folder by name
    request = ListFileRequest.builder() \
        .folder_token(current_folder_token) \
        .page_size(50) \
        .build()
    response = client.drive.v1.file.list(request)

    if not response.success():
        print(f"✗ Error: {response.code} - {response.msg}")
        return

    data = response.data
    if not data or not data.files:
        print(f"✗ No such directory: {dir_name}")
        return

    # Find the folder
    for item in data.files:
        if item.name == dir_name and item.type == "folder":
            token = item.token

            # Check if folder is empty by listing its contents
            check_request = ListFileRequest.builder() \
                .folder_token(token) \
                .page_size(1) \
                .build()
            check_response = client.drive.v1.file.list(check_request)

            if check_response.success() and check_response.data:
                files = check_response.data.files or []
                if files:
                    print(f"✗ Directory '{dir_name}' is not empty")
                    return

            # Delete the empty folder
            delete_request = DeleteFileRequest.builder() \
                .file_token(token) \
                .type("folder") \
                .build()
            delete_response = client.drive.v1.file.delete(delete_request)

            if delete_response.success():
                print(f"✓ Removed directory: {dir_name}")
            else:
                print(f"✗ Failed to remove directory '{dir_name}': {delete_response.code} - {delete_response.msg}")
            return

    print(f"✗ No such directory: {dir_name}")


def cmd_chmod(args):
    """Share file permissions to user. Usage: chmod user_name permission_level file_name
    permission_level: 0=none, r=view, w=edit, x=full_access"""
    global current_folder_token

    if len(args) != 3:
        print("Usage: chmod user_name permission_level file_name")
        print("  user_name: Feishu user name or user_id")
        print("  permission_level: 0 (none), r (view), w (edit), x (full_access)")
        print("  file_name: Name of file to share")
        print("Examples:")
        print("  chmod alice r doc1       # Give alice view permission")
        print("  chmod bob w sheet1       # Give bob edit permission")
        print("  chmod charlie x app1     # Give charlie full access")
        print("  chmod alice 0 doc1       # Remove alice's permission")
        return

    user_name = args[0]
    perm_level_short = args[1]
    file_name = args[2]

    # Map permission level (now supports 4 levels)
    perm_map = {
        '0': 'none',
        'r': 'view',
        'w': 'edit',
        'x': 'full_access'
    }

    if perm_level_short not in perm_map:
        print(f"Error: Invalid permission level '{perm_level_short}'. Use 0, r, w, or x.")
        return

    new_perm_level = perm_map[perm_level_short]

    # Find file by name in current folder
    request = ListFileRequest.builder() \
        .folder_token(current_folder_token) \
        .page_size(50) \
        .build()
    response = client.drive.v1.file.list(request)

    if not response.success():
        print(f"Error listing files: {response.code} - {response.msg}")
        return

    data = response.data
    if not data or not data.files:
        print(f"No such file: {file_name}")
        return

    # Find matching file
    target_file = None
    for item in data.files:
        if item.name == file_name:
            target_file = item
            break

    if not target_file:
        print(f"No such file: {file_name}")
        return

    file_token = target_file.token
    file_type = target_file.type

    # Map file type to API type
    type_map = {
        "doc": "docx",
        "sheet": "sheet",
        "bitable": "bitable",
        "folder": "folder"
    }
    api_file_type = type_map.get(file_type, file_type)

    # Find user by name (search in company users)
    open_id = find_user_by_name(user_name)
    if not open_id:
        print(f"✗ User not found: {user_name}")
        return

    # Check current permission level
    current_perm = get_user_permission(file_token, api_file_type, open_id)

    try:
        if current_perm == 'none' and new_perm_level != 'none':
            # No current permission, create new one
            perm_request = CreatePermissionMemberRequest.builder() \
                .token(file_token) \
                .type(api_file_type) \
                .request_body(BaseMember.builder()
                    .member_type("openid")
                    .member_id(open_id)
                    .perm(new_perm_level)
                    .perm_type("container")
                    .type("user")
                    .build()) \
                .build()
            perm_response = client.drive.v1.permission_member.create(perm_request)
            action = "Added"

        elif current_perm != 'none' and new_perm_level == 'none':
            # Remove permission - use delete API
            # Need to get the permission_id first
            member_id = get_permission_id(file_token, api_file_type, open_id)
            if member_id:
                perm_request = DeletePermissionMemberRequest.builder() \
                    .token(file_token) \
                    .type(api_file_type) \
                    .member_id(member_id) \
                    .member_type("openid") \
                    .request_body(DeletePermissionMemberRequestBody.builder()
                        .type("user")
                        .perm_type("container")
                        .build()) \
                    .build()
                perm_response = client.drive.v1.permission_member.delete(perm_request)
                action = "Removed"
            else:
                print(f"✗ Could not find permission to remove for {user_name}")
                return

        elif current_perm != 'none' and new_perm_level != 'none':
            # Update existing permission
            member_id = get_permission_id(file_token, api_file_type, open_id)
            if member_id:
                perm_request = UpdatePermissionMemberRequest.builder() \
                    .token(file_token) \
                    .type(api_file_type) \
                    .member_id(member_id) \
                    .request_body(BaseMember.builder()
                    	.member_type("openid")
                        .perm(new_perm_level)
                        .perm_type("container")
                        .type("user")
                        .build()) \
                    .build()
                perm_response = client.drive.v1.permission_member.update(perm_request)
                action = "Updated"
            else:
                # No existing permission found, create new
                perm_request = CreatePermissionMemberRequest.builder() \
                    .token(file_token) \
                    .type(api_file_type) \
                    .request_body(BaseMember.builder()
                        .member_type("openid")
                        .member_id(open_id)
                        .perm(new_perm_level)
                        .perm_type("container")
                        .type("user")
                        .build()) \
                    .build()
                perm_response = client.drive.v1.permission_member.create(perm_request)
                action = "Added"
        else:
            # Both are none - nothing to do
            print(f"ℹ No permission change needed for {user_name}")
            return

        if perm_response.success():
            if new_perm_level == 'none':
                print(f"✓ {action} permission for '{file_name}' from {user_name}")
            else:
                print(f"✓ {action} '{file_name}' permission for {user_name} ({new_perm_level})")
        else:
            print(f"✗ Failed to change permission for {user_name}: {perm_response.code} - {perm_response.msg}")
    except Exception as e:
        print(f"✗ Error changing permission for {user_name}: {e}")


def find_user_by_name(name):
    """Find user Open ID by name from company users."""
    page_token = None

    while True:
        request = ListUserRequest.builder() \
            .page_size(50)
        if page_token:
            request = request.page_token(page_token)
        request = request.build()

        response = client.contact.v3.user.list(request)

        if not response.success():
            return None

        data = response.data
        if not data:
            break

        for user in data.items or []:
            if user.name == name or user.open_id == name:
                return user.open_id

        if not data.has_more:
            break
        page_token = data.page_token

    return None


def get_user_permission(file_token, file_type, open_id):
    """Get current permission level for a user on a file. Returns 'none' if no permission."""
    try:
        request = ListPermissionMemberRequest.builder() \
            .token(file_token) \
            .type(file_type) \
            .build()
        response = client.drive.v1.permission_member.list(request)

        if not response.success():
            return 'none'

        data = response.data
        if not data or not data.items:
            return 'none'

        # Find the user's permission using Open ID
        for member in data.items:
            if member.member_id == open_id:
                return member.perm or 'none'

        return 'none'
    except Exception:
        return 'none'


def get_permission_id(file_token, file_type, open_id):
    """Get permission ID (which is the Open ID) for a user on a file (needed for update/delete)."""
    try:
        request = ListPermissionMemberRequest.builder() \
            .token(file_token) \
            .type(file_type) \
            .build()
        response = client.drive.v1.permission_member.list(request)

        if not response.success():
            return None

        data = response.data
        if not data or not data.items:
            return None

        # Find the user's permission using Open ID (member_id is the Open ID)
        for member in data.items:
            if member.member_id == open_id:
                return member.member_id

        return None
    except Exception:
        return None


def cmd_users(args):
    """List users in the company."""
    users = []
    page_token = None

    while True:
        # Build request using high-level API
        request = ListUserRequest.builder() \
            .page_size(50)

        if page_token:
            request = request.page_token(page_token)

        request = request.build()

        # Call API using high-level client
        response = client.contact.v3.user.list(request)

        if not response.success():
            print(f"API Error: {response.code} - {response.msg}")
            print("Note: Listing users may require specific permissions.")
            return

        data = response.data
        if data is None:
            break

        items = data.items or []
        users.extend(items)

        if not data.has_more:
            break
        page_token = data.page_token

    if not users:
        print("No users found or insufficient permissions.")
        return

    print(f"\nUsers ({len(users)} total):")
    print("-" * 50)

    for user in users:
        name = user.name or "Unknown"
        # email = user.email or "N/A"
        # mobile = user.mobile or "N/A"
        open_id = user.open_id or "N/A"
        print(f"  👤 {name}")
        # print(f"     Email: {email}")
        # print(f"     Mobile: {mobile}")
        print(f"     Open ID: {open_id}")
        print()


def cmd_help(args):
    """Show help information."""
    print("""
Available commands:
  ls              - List files and directories in current folder
  cd [dir|..]     - Change directory (cd alone goes to root)
  mkdir <name>    - Create a new directory
  rmdir <name>    - Remove empty directory
  rm [-r] [-f] <name> - Remove file (-r for recursive, -f for force)
  new <type> <name> - Create a new file (type: doc, sheet, app)
  chmod <user> <perm> <file> - Share file permissions (0=none, r=view, w=edit, x=full)
  users           - List users in the company
  help            - Show this help message
  quit            - Exit the CLI (or use Ctrl+C)

Shortcuts:
  Ctrl+C          - Exit the CLI
""")


def cmd_quit(args):
    """Exit the CLI."""
    print("Goodbye!")
    sys.exit(0)


# Command registry
COMMANDS = {
    "ls": cmd_ls,
    "cd": cmd_cd,
    "mkdir": cmd_mkdir,
    "rmdir": cmd_rmdir,
    "rm": cmd_rm,
    "chmod": cmd_chmod,
    "new": cmd_new,
    "users": cmd_users,
    "help": cmd_help,
    "quit": cmd_quit,
}


def execute_command(cmd_line):
    """Parse and execute a command line."""
    parts = cmd_line.strip().split()
    if not parts:
        return

    cmd = parts[0].lower()
    args = parts[1:]

    if cmd in COMMANDS:
        try:
            COMMANDS[cmd](args)
        except Exception as e:
            print(f"Error executing command: {e}")
    else:
        print(f"Unknown command: {cmd}")
        print("Type 'help' for available commands.")


def main():
    global client

    print("Feishu Interactive CLI")
    print("=" * 40)

    # Load credentials
    app_id = os.getenv("FEISHU_APP_ID")
    app_secret = os.getenv("FEISHU_APP_SECRET")

    if not app_id or not app_secret:
        print("Error: FEISHU_APP_ID and FEISHU_APP_SECRET must be set in .env file")
        print("Create a .env file with:")
        print("  FEISHU_APP_ID=your_app_id")
        print("  FEISHU_APP_SECRET=your_app_secret")
        sys.exit(1)

    # Create client
    client = create_client(app_id, app_secret)
    print(f"✓ Connected to Feishu (App ID: {app_id[:8]}...)")
    print("✓ Using root folder")

    print("\nType 'help' for available commands, 'quit' to exit.")
    print("-" * 40)

    # Setup prompt session with auto-completion
    command_completer = WordCompleter(
        list(COMMANDS.keys()) + ['doc', 'sheet', 'app', '..'],
        ignore_case=True
    )

    style = Style.from_dict({
        'prompt': 'ansicyan bold',
    })

    session = PromptSession(
        completer=command_completer,
        style=style,
    )

    # Main loop
    while True:
        try:
            # Show current path in prompt
            prompt_str = f"feishu{current_path}> "
            prompt_text = FormattedText([
                ('class:prompt', prompt_str)
            ])
            cmd_line = session.prompt(prompt_text)
            execute_command(cmd_line)
        except KeyboardInterrupt:
            print("\nGoodbye!")
            break
        except EOFError:
            print("\nGoodbye!")
            break


if __name__ == "__main__":
    main()


