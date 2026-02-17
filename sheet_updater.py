from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib import error, parse, request

from dotenv import load_dotenv


FEISHU_API_BASE_URL = "https://open.feishu.cn/open-apis"
STEAM_STORE_BASE_URL = "https://store.steampowered.com"

logger = logging.getLogger("sheet_updater")


HEADER_ALIASES: Dict[str, set[str]] = {
    "game_id": {
        "gameid",
        "appid",
        "steamappid",
        "steamapp",
        "steamid",
        "id",
        "应用id",
        "游戏id",
        "steam应用id",
    },
    "game_name": {
        "name",
        "gamename",
        "title",
        "游戏名",
        "游戏名称",
        "名称",
    },
    "original_price_cny": {
        "price",
        "originalprice",
        "originprice",
        "listprice",
        "regularprice",
        "msrp",
        "价格",
        "原价",
        "原始价格",
        "售价",
    },
    "current_price_cny": {
        "currentprice",
        "saleprice",
        "discountprice",
        "finalprice",
        "现价",
        "折后价",
        "当前价格",
    },
    "discount_percent": {
        "discount",
        "discountpercent",
        "折扣",
        "折扣率",
    },
    "positive_rate": {
        "positiverate",
        "reviewrate",
        "favorablerate",
        "好评率",
        "好评",
        "好评百分比",
    },
    "recommendation_count": {
        "recommendationcount",
        "recommendations",
        "rec_count",
        "推荐数",
        "推荐数量",
        "推荐",
    },
}


def normalize_header(text: str) -> str:
    normalized = text.strip().lower()
    normalized = normalized.replace("（", "(").replace("）", ")")
    return re.sub(r"[\s_\-\(\)\[\]\{\}/%￥¥:：]+", "", normalized)


NORMALIZED_HEADER_ALIASES: Dict[str, set[str]] = {
    field: {normalize_header(alias) for alias in aliases} for field, aliases in HEADER_ALIASES.items()
}


@dataclass
class AppConfig:
    app_id: str
    app_secret: str
    spreadsheet_title: str
    spreadsheet_token: Optional[str]
    sheet_title: Optional[str]
    search_folder_token: str
    timeout_seconds: int
    max_rows_to_read: int
    max_columns_to_read: int
    dry_run: bool
    batch_size: int
    inspect_only: bool
    inspect_limit: int

    @staticmethod
    def _parse_int(value: str | None, default: int) -> int:
        if value is None or value == "":
            return default
        try:
            return int(value)
        except ValueError:
            return default

    @staticmethod
    def _parse_cli_int(value: Optional[int], fallback: int) -> int:
        if value is None:
            return fallback
        return value

    @classmethod
    def from_env_and_args(cls, args: argparse.Namespace) -> "AppConfig":
        app_id = os.getenv("FEISHU_APP_ID", "").strip()
        app_secret = os.getenv("FEISHU_APP_SECRET", "").strip()

        if not app_id or not app_secret:
            raise ValueError("FEISHU_APP_ID and FEISHU_APP_SECRET are required.")

        spreadsheet_title = (
            args.spreadsheet_title
            or os.getenv("FEISHU_SPREADSHEET_TITLE", "").strip()
            or "多人游戏推荐"
        )

        spreadsheet_token = args.spreadsheet_token or os.getenv("FEISHU_SPREADSHEET_TOKEN", "").strip() or None
        sheet_title = args.sheet_title or os.getenv("FEISHU_SHEET_TITLE", "").strip() or None
        search_folder_token = (
            args.search_folder_token
            if args.search_folder_token is not None
            else os.getenv("FEISHU_SEARCH_FOLDER_TOKEN", "").strip()
        )

        timeout_seconds = cls._parse_int(os.getenv("SHEET_UPDATER_TIMEOUT_SECONDS"), 20)
        max_rows_to_read = cls._parse_int(os.getenv("SHEET_UPDATER_MAX_ROWS"), 5000)
        max_columns_to_read = cls._parse_int(os.getenv("SHEET_UPDATER_MAX_COLUMNS"), 60)
        batch_size = cls._parse_int(os.getenv("SHEET_UPDATER_BATCH_SIZE"), 300)
        inspect_limit = cls._parse_cli_int(
            args.inspect_limit,
            cls._parse_int(os.getenv("SHEET_UPDATER_INSPECT_LIMIT"), 20),
        )

        dry_run = bool(args.dry_run)
        inspect_only = bool(args.inspect)

        return cls(
            app_id=app_id,
            app_secret=app_secret,
            spreadsheet_title=spreadsheet_title,
            spreadsheet_token=spreadsheet_token,
            sheet_title=sheet_title,
            search_folder_token=search_folder_token,
            timeout_seconds=max(5, timeout_seconds),
            max_rows_to_read=max(2, max_rows_to_read),
            max_columns_to_read=max(1, max_columns_to_read),
            dry_run=dry_run,
            batch_size=max(1, batch_size),
            inspect_only=inspect_only,
            inspect_limit=max(1, inspect_limit),
        )


@dataclass
class GameSnapshot:
    app_id: int
    game_name: Optional[str]
    original_price_cny: Optional[float]
    current_price_cny: Optional[float]
    discount_percent: Optional[int]
    positive_rate: Optional[float]
    recommendation_count: Optional[int]


class FeishuApiClient:
    def __init__(self, app_id: str, app_secret: str, timeout_seconds: int = 20) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.timeout_seconds = timeout_seconds

        self._tenant_access_token: Optional[str] = None
        self._tenant_access_token_expires_at: float = 0.0

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        requires_auth: bool = True,
    ) -> Dict[str, Any]:
        params = {k: v for k, v in (query or {}).items() if v is not None}
        url = f"{FEISHU_API_BASE_URL}{path}"
        if params:
            url = f"{url}?{parse.urlencode(params)}"

        headers = {"Content-Type": "application/json; charset=utf-8"}
        if requires_auth:
            headers["Authorization"] = f"Bearer {self.get_tenant_access_token()}"

        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request_obj = request.Request(url=url, data=payload, headers=headers, method=method)

        try:
            with request.urlopen(request_obj, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except error.HTTPError as exc:
            raw_error = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Feishu API HTTP error {exc.code}: {raw_error}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"Feishu API request failed: {exc}") from exc

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON from Feishu API: {raw[:300]}") from exc

        code = parsed.get("code", 0)
        if code != 0:
            raise RuntimeError(
                f"Feishu API returned code={code}, msg={parsed.get('msg', 'unknown error')}, "
                f"path={path}"
            )

        return parsed

    def get_tenant_access_token(self) -> str:
        now = time.time()
        if self._tenant_access_token and now < self._tenant_access_token_expires_at - 60:
            return self._tenant_access_token

        response = self._request_json(
            "POST",
            "/auth/v3/tenant_access_token/internal",
            body={"app_id": self.app_id, "app_secret": self.app_secret},
            requires_auth=False,
        )

        token = response.get("tenant_access_token")
        expire_seconds = int(response.get("expire", 7200))

        if not token:
            raise RuntimeError("Feishu auth response did not include tenant_access_token.")

        self._tenant_access_token = token
        self._tenant_access_token_expires_at = now + max(60, expire_seconds)
        return token

    def list_drive_files(self, folder_token: str, page_token: Optional[str] = None) -> Dict[str, Any]:
        query = {
            "folder_token": folder_token,
            "page_size": 200,
            "page_token": page_token,
        }
        response = self._request_json("GET", "/drive/v1/files", query=query)
        return response.get("data", {})

    def find_spreadsheet_token_by_title(self, spreadsheet_title: str, root_folder_token: str) -> Optional[str]:
        queue: List[str] = [root_folder_token]
        visited: set[str] = set()

        while queue:
            folder_token = queue.pop(0)
            if folder_token in visited:
                continue
            visited.add(folder_token)

            page_token: Optional[str] = None
            has_more = True

            while has_more:
                data = self.list_drive_files(folder_token=folder_token, page_token=page_token)
                files = data.get("files", [])

                for item in files:
                    item_type = item.get("type")
                    item_name = item.get("name")
                    item_token = item.get("token")

                    if item_type == "sheet" and item_name == spreadsheet_title:
                        return item_token

                    if item_type == "folder" and item_token and item_token not in visited:
                        queue.append(item_token)

                has_more = bool(data.get("has_more"))
                page_token = data.get("next_page_token")

        return None

    def get_spreadsheet_metainfo(self, spreadsheet_token: str) -> Dict[str, Any]:
        response = self._request_json("GET", f"/sheets/v2/spreadsheets/{spreadsheet_token}/metainfo")
        return response.get("data", {})

    def read_range(self, spreadsheet_token: str, range_notation: str) -> List[List[Any]]:
        encoded_range = parse.quote(range_notation, safe="")
        response = self._request_json(
            "GET",
            f"/sheets/v2/spreadsheets/{spreadsheet_token}/values/{encoded_range}",
        )
        value_range = response.get("data", {}).get("valueRange", {})
        return value_range.get("values", [])

    def batch_update_values(self, spreadsheet_token: str, value_ranges: List[Dict[str, Any]]) -> None:
        self._request_json(
            "POST",
            f"/sheets/v2/spreadsheets/{spreadsheet_token}/values_batch_update",
            body={"valueRanges": value_ranges},
        )


class SteamApiClient:
    def __init__(self, timeout_seconds: int = 20) -> None:
        self.timeout_seconds = timeout_seconds
        self._cache: Dict[int, Optional[GameSnapshot]] = {}

    def _get_json(self, url: str, query: Dict[str, Any]) -> Dict[str, Any]:
        request_url = f"{url}?{parse.urlencode(query)}"
        request_obj = request.Request(
            request_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; GameSheetUpdater/1.0)"},
            method="GET",
        )

        try:
            with request.urlopen(request_obj, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except error.HTTPError as exc:
            raw_error = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Steam API HTTP error {exc.code}: {raw_error}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"Steam API request failed: {exc}") from exc

        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON from Steam API: {raw[:300]}") from exc

    def _fetch_app_details(self, app_id: int) -> Optional[Dict[str, Any]]:
        payload = self._get_json(
            f"{STEAM_STORE_BASE_URL}/api/appdetails",
            {
                "appids": str(app_id),
                "cc": "cn",
                "l": "schinese",
            },
        )
        app_data = payload.get(str(app_id), {})
        if not app_data.get("success"):
            return None
        return app_data.get("data") or None

    def _fetch_review_summary(self, app_id: int) -> Optional[Dict[str, Any]]:
        payload = self._get_json(
            f"{STEAM_STORE_BASE_URL}/appreviews/{app_id}",
            {
                "json": "1",
                "language": "all",
                "purchase_type": "all",
                "filter": "summary",
                "num_per_page": "0",
            },
        )
        if payload.get("success") != 1:
            return None
        return payload.get("query_summary") or None

    def get_game_snapshot(self, app_id: int) -> Optional[GameSnapshot]:
        if app_id in self._cache:
            return self._cache[app_id]

        app_details = self._fetch_app_details(app_id)
        if app_details is None:
            self._cache[app_id] = None
            return None

        game_name = app_details.get("name")
        original_price_cny: Optional[float] = None
        current_price_cny: Optional[float] = None
        discount_percent: Optional[int] = None

        if app_details.get("is_free"):
            original_price_cny = 0.0
            current_price_cny = 0.0
            discount_percent = 0
        else:
            price_overview = app_details.get("price_overview") or {}
            initial = price_overview.get("initial")
            final = price_overview.get("final")
            discount = price_overview.get("discount_percent")

            if initial is not None:
                original_price_cny = float(initial) / 100.0
            if final is not None:
                current_price_cny = float(final) / 100.0
            if discount is not None:
                discount_percent = int(discount)

        review_summary: Optional[Dict[str, Any]] = None
        try:
            review_summary = self._fetch_review_summary(app_id)
        except Exception as exc:
            logger.warning("Failed to fetch Steam review summary for app_id=%s: %s", app_id, exc)

        positive_rate: Optional[float] = None
        if review_summary:
            total_positive = int(review_summary.get("total_positive", 0))
            total_reviews = int(review_summary.get("total_reviews", 0))
            if total_reviews > 0:
                positive_rate = total_positive * 100.0 / total_reviews

        snapshot = GameSnapshot(
            app_id=app_id,
            game_name=game_name,
            original_price_cny=original_price_cny,
            current_price_cny=current_price_cny,
            discount_percent=discount_percent,
            positive_rate=positive_rate,
            recommendation_count=None,
        )
        self._cache[app_id] = snapshot
        return snapshot


class SheetUpdater:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.feishu = FeishuApiClient(
            app_id=config.app_id,
            app_secret=config.app_secret,
            timeout_seconds=config.timeout_seconds,
        )
        self.steam = SteamApiClient(timeout_seconds=config.timeout_seconds)

    def resolve_spreadsheet_token(self) -> str:
        if self.config.spreadsheet_token:
            return self.config.spreadsheet_token

        logger.info("Searching spreadsheet by title: %s", self.config.spreadsheet_title)
        token = self.feishu.find_spreadsheet_token_by_title(
            spreadsheet_title=self.config.spreadsheet_title,
            root_folder_token=self.config.search_folder_token,
        )
        if not token:
            raise RuntimeError(
                "Spreadsheet token was not provided and spreadsheet title lookup failed. "
                "Set FEISHU_SPREADSHEET_TOKEN or verify FEISHU_SPREADSHEET_TITLE and permissions."
            )

        self.config.spreadsheet_token = token
        return token

    def _resolve_target_sheet(self, spreadsheet_token: str) -> Tuple[str, str, int, int]:
        meta = self.feishu.get_spreadsheet_metainfo(spreadsheet_token)
        sheets = meta.get("sheets") or []
        if not sheets:
            raise RuntimeError("The spreadsheet does not contain any sheets.")

        target_sheet: Optional[Dict[str, Any]] = None
        if self.config.sheet_title:
            for sheet in sheets:
                if sheet.get("title") == self.config.sheet_title:
                    target_sheet = sheet
                    break
            if target_sheet is None:
                raise RuntimeError(f"Sheet title not found: {self.config.sheet_title}")
        else:
            target_sheet = sheets[0]

        sheet_id = target_sheet.get("sheetId")
        sheet_title = target_sheet.get("title") or ""
        if not sheet_id:
            raise RuntimeError("Target sheet metadata did not include sheetId.")

        row_count = int(target_sheet.get("rowCount", 2000))
        column_count = int(target_sheet.get("columnCount", 26))
        return sheet_id, sheet_title, row_count, column_count

    @staticmethod
    def _column_name(index_zero_based: int) -> str:
        if index_zero_based < 0:
            raise ValueError("Column index must be >= 0")

        name = ""
        current = index_zero_based
        while True:
            current, remainder = divmod(current, 26)
            name = chr(ord("A") + remainder) + name
            if current == 0:
                break
            current -= 1
        return name

    @staticmethod
    def _extract_app_id(value: Any) -> Optional[int]:
        if value is None:
            return None

        text = str(value).strip()
        if not text:
            return None

        if text.isdigit():
            return int(text)

        try:
            numeric = float(text)
            if numeric.is_integer() and numeric > 0:
                return int(numeric)
        except ValueError:
            pass

        url_match = re.search(r"/app/(\d+)", text)
        if url_match:
            return int(url_match.group(1))

        digit_match = re.search(r"\b(\d{3,})\b", text)
        if digit_match:
            return int(digit_match.group(1))

        return None

    @staticmethod
    def _detect_columns(header_row: Sequence[Any]) -> Dict[str, int]:
        detected: Dict[str, int] = {}

        for index, header in enumerate(header_row):
            normalized = normalize_header(str(header))
            if not normalized:
                continue

            for field, aliases in NORMALIZED_HEADER_ALIASES.items():
                if field in detected:
                    continue
                if normalized in aliases:
                    detected[field] = index
                    break

        return detected

    @staticmethod
    def _detect_review_columns(header_row: Sequence[Any]) -> List[int]:
        review_column_indices: List[int] = []
        review_pattern = re.compile(r"^评价\d*$")

        for index, header in enumerate(header_row):
            header_text = str(header).strip()
            if review_pattern.match(header_text):
                review_column_indices.append(index)

        return sorted(review_column_indices)

    @staticmethod
    def _calculate_recommendation_count(row: Sequence[Any], review_column_indices: List[int]) -> int:
        if not review_column_indices:
            return 0

        recommended = 0
        not_recommended = 0

        for col_index in review_column_indices:
            if col_index >= len(row):
                continue

            if row[col_index] is None:
                continue
            review_text = str(row[col_index]).strip()
            if not review_text:
                continue

            if "不好玩" in review_text or "不推荐" in review_text:
                not_recommended += 1
            else:
                recommended += 1

        return recommended - not_recommended

    @staticmethod
    def _safe_get(row: Sequence[Any], index: int) -> Any:
        if index < len(row):
            return row[index]
        return ""

    @staticmethod
    def _format_price(value: Optional[float]) -> Optional[str]:
        if value is None:
            return None
        return f"{value:.2f}"

    @staticmethod
    def _format_percentage(value: Optional[float], decimals: int = 1) -> Optional[str]:
        if value is None:
            return None
        return f"{value:.{decimals}f}%"

    @classmethod
    def _is_row_empty(cls, row: Sequence[Any]) -> bool:
        return all(cls._normalize_cell_text(cell) == "" for cell in row)

    @classmethod
    def _trim_trailing_empty_rows(cls, rows: List[List[Any]]) -> List[List[Any]]:
        if not rows:
            return rows

        last_non_empty_index = 0
        for index, row in enumerate(rows):
            if not cls._is_row_empty(row):
                last_non_empty_index = index

        return rows[: last_non_empty_index + 1]

    @staticmethod
    def _normalize_cell_text(value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    def _log_sheet_snapshot(
        self,
        rows: Sequence[Sequence[Any]],
        detected_columns: Dict[str, int],
    ) -> None:
        if not rows:
            logger.info("Sheet snapshot: no rows available.")
            return

        logger.info("Sheet snapshot header: %s", json.dumps(list(rows[0]), ensure_ascii=False))
        logger.info("Sheet snapshot data rows: %s", max(0, len(rows) - 1))

        game_id_column = detected_columns.get("game_id")
        logged_rows = 0
        skipped_empty_rows = 0

        for index, row in enumerate(rows[1:], start=2):
            if self._is_row_empty(row):
                skipped_empty_rows += 1
                continue

            raw_value = self._safe_get(row, game_id_column) if game_id_column is not None else None
            parsed_app_id = self._extract_app_id(raw_value) if game_id_column is not None else None
            logger.info(
                "Sheet snapshot row %s game_id_raw=%r parsed_app_id=%s row=%s",
                index,
                raw_value,
                parsed_app_id,
                json.dumps(list(row), ensure_ascii=False),
            )

            logged_rows += 1
            if logged_rows >= self.config.inspect_limit:
                break

        logger.info(
            "Sheet snapshot summary: logged_non_empty_rows=%s, skipped_empty_rows=%s",
            logged_rows,
            skipped_empty_rows,
        )

    def _build_cell_updates(
        self,
        sheet_id: str,
        rows: Sequence[Sequence[Any]],
        detected_columns: Dict[str, int],
        review_column_indices: List[int],
    ) -> List[Dict[str, Any]]:
        if "game_id" not in detected_columns:
            raise RuntimeError("Could not find a game ID column from the header row.")

        updates: List[Dict[str, Any]] = []
        game_id_column = detected_columns["game_id"]

        total_data_rows = max(0, len(rows) - 1)
        parsed_app_ids = 0
        steam_missing = 0
        rows_with_updates = 0

        for row_number, row in enumerate(rows[1:], start=2):
            app_id = self._extract_app_id(self._safe_get(row, game_id_column))
            if app_id is None:
                continue

            parsed_app_ids += 1

            try:
                snapshot = self.steam.get_game_snapshot(app_id)
            except Exception as exc:
                logger.warning("Failed to fetch Steam data for app_id=%s: %s", app_id, exc)
                steam_missing += 1
                continue

            if snapshot is None:
                logger.warning("Steam data was not available for app_id=%s", app_id)
                steam_missing += 1
                continue

            recommendation_count = self._calculate_recommendation_count(row, review_column_indices)

            field_values: Dict[str, Optional[str]] = {
                "game_name": snapshot.game_name,
                "original_price_cny": self._format_price(snapshot.original_price_cny),
                "current_price_cny": self._format_price(snapshot.current_price_cny),
                "discount_percent": (
                    f"{snapshot.discount_percent}%" if snapshot.discount_percent is not None else None
                ),
                "positive_rate": self._format_percentage(snapshot.positive_rate, decimals=1),
                "recommendation_count": str(recommendation_count),
            }

            for field, value in field_values.items():
                column_index = detected_columns.get(field)
                if column_index is None:
                    continue
                if value is None:
                    continue

                existing_value = self._normalize_cell_text(self._safe_get(row, column_index))
                incoming_value = self._normalize_cell_text(value)
                if existing_value == incoming_value:
                    continue

                column_name = self._column_name(column_index)
                updates.append(
                    {
                        "range": f"{sheet_id}!{column_name}{row_number}:{column_name}{row_number}",
                        "values": [[value]],
                    }
                )

            if any(
                detected_columns.get(field) is not None
                and field_values[field] is not None
                and self._normalize_cell_text(self._safe_get(row, detected_columns[field]))
                != self._normalize_cell_text(field_values[field])
                for field in field_values
                if detected_columns.get(field) is not None
            ):
                rows_with_updates += 1

        logger.info(
            "Update scan summary: data_rows=%s, rows_with_parsed_app_id=%s, "
            "steam_unavailable=%s, rows_with_changes=%s, generated_cell_updates=%s",
            total_data_rows,
            parsed_app_ids,
            steam_missing,
            rows_with_updates,
            len(updates),
        )

        if parsed_app_ids == 0:
            logger.warning(
                "No valid game IDs were parsed from the game_id column. "
                "Fill each game row with a Steam app ID before running updates."
            )

        return updates

    def run_once(self) -> None:
        spreadsheet_token = self.resolve_spreadsheet_token()
        sheet_id, sheet_title, row_count, column_count = self._resolve_target_sheet(spreadsheet_token)

        read_rows = min(max(2, row_count), self.config.max_rows_to_read)
        read_columns = min(max(1, column_count), self.config.max_columns_to_read)
        end_column = self._column_name(read_columns - 1)
        read_range = f"{sheet_id}!A1:{end_column}{read_rows}"

        logger.info("Reading data range: %s", read_range)
        rows = self.feishu.read_range(spreadsheet_token=spreadsheet_token, range_notation=read_range)
        rows = self._trim_trailing_empty_rows(rows)

        if not rows:
            raise RuntimeError("The target sheet has no readable data.")

        header_row = rows[0]
        detected_columns = self._detect_columns(header_row)
        review_column_indices = self._detect_review_columns(header_row)

        logger.info("Target sheet: %s (%s)", sheet_title or "<unnamed>", sheet_id)
        logger.info("Detected columns: %s", json.dumps(detected_columns, ensure_ascii=False))
        logger.info("Detected review columns (for recommendation count): %s", review_column_indices)
        self._log_sheet_snapshot(rows=rows, detected_columns=detected_columns)

        if self.config.inspect_only:
            if "game_id" not in detected_columns:
                logger.warning(
                    "Inspect mode completed without a detected game_id column. "
                    "Add a recognizable header such as game_id or appid."
                )
            logger.info("Inspect mode enabled. Exiting after sheet snapshot.")
            return

        if "game_id" not in detected_columns:
            raise RuntimeError(
                "No game ID column was detected. Add a recognizable game ID header, "
                "for example: game_id or appid."
            )

        updates = self._build_cell_updates(
            sheet_id=sheet_id, rows=rows, detected_columns=detected_columns, review_column_indices=review_column_indices
        )

        if not updates:
            logger.info("No cell updates were generated.")
            return

        logger.info("Prepared %s cell updates.", len(updates))

        if self.config.dry_run:
            preview = updates[: min(10, len(updates))]
            logger.info("Dry run enabled. First updates preview: %s", json.dumps(preview, ensure_ascii=False))
            return

        for batch_index in range(0, len(updates), self.config.batch_size):
            batch = updates[batch_index : batch_index + self.config.batch_size]
            self.feishu.batch_update_values(spreadsheet_token=spreadsheet_token, value_ranges=batch)

        logger.info("Successfully applied %s updates.", len(updates))


def seconds_until_next_hour(now: Optional[datetime] = None) -> Tuple[float, datetime]:
    current = now or datetime.now()
    next_run = (current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    seconds = (next_run - current).total_seconds()
    return max(seconds, 1.0), next_run


def run_with_scheduler(updater: SheetUpdater, run_once: bool) -> None:
    try:
        updater.run_once()
    except Exception:
        logger.exception("Initial update run failed.")
        if run_once:
            raise

    if run_once:
        return

    while True:
        wait_seconds, next_run_time = seconds_until_next_hour()
        logger.info(
            "Next run scheduled at %s (in %.0f seconds)",
            next_run_time.strftime("%Y-%m-%d %H:%M:%S"),
            wait_seconds,
        )
        time.sleep(wait_seconds)

        try:
            updater.run_once()
        except Exception:
            logger.exception("Scheduled update run failed.")


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sync Feishu Sheets game rows with Steam data.")
    parser.add_argument("--once", action="store_true", help="Run a single update and exit.")
    parser.add_argument("--dry-run", action="store_true", help="Read data and prepare updates without writing.")
    parser.add_argument("--spreadsheet-token", help="Override FEISHU_SPREADSHEET_TOKEN.")
    parser.add_argument("--spreadsheet-title", help="Override FEISHU_SPREADSHEET_TITLE.")
    parser.add_argument("--sheet-title", help="Optional target sheet title inside the spreadsheet.")
    parser.add_argument(
        "--search-folder-token",
        help="Optional folder token where spreadsheet lookup starts. Defaults to FEISHU_SEARCH_FOLDER_TOKEN.",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="Read and print header plus sample rows with parsed game IDs, then exit.",
    )
    parser.add_argument(
        "--inspect-limit",
        type=int,
        default=None,
        help="Maximum number of data rows to print in inspect mode (default: 20).",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging.")
    return parser


def main() -> int:
    load_dotenv()

    args = build_argument_parser().parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    try:
        config = AppConfig.from_env_and_args(args)
        updater = SheetUpdater(config)
        run_with_scheduler(updater=updater, run_once=args.once)
    except KeyboardInterrupt:
        logger.info("Updater stopped by user.")
        return 0
    except Exception:
        logger.exception("Updater stopped due to an unrecoverable error.")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
