from __future__ import annotations

import base64
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, time
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from source_fetcher import (
    REPORTS,
    IST,
    ReportSpec,
    _stamps,
    fetch_current_sources,
    gmail_export_urls,
    scan_cloudfront,
    verify_csv,
)


class SourceFetcherTests(unittest.TestCase):
    def test_fg_checks_rotated_folder_and_late_window(self) -> None:
        fg = REPORTS[0]
        self.assertIn("6a9e5934547c863b8a4e8d33", fg.base_urls[0])
        self.assertEqual(fg.scan_windows[-1][1], time(12, 5))

    def test_stamps_are_newest_first_inside_each_window(self) -> None:
        stamps = _stamps(
            date(2026, 9, 7),
            ((time(10, 0, 0), time(10, 0, 2)),),
        )
        self.assertEqual(
            stamps,
            ["07092026100002", "07092026100001", "07092026100000"],
        )

    @patch("source_fetcher._url_exists")
    def test_scan_returns_latest_hit_from_rotated_folder(self, exists) -> None:
        exists.side_effect = lambda url: (
            "new-folder" in url and url.endswith("07092026100002.csv")
        )
        spec = ReportSpec(
            key="fg",
            label="FG INVENTORY REPORT",
            base_urls=("https://example.test/new-folder/", "https://example.test/old/"),
            encoded_prefix="FG%20INVENTORY%20REPORT_",
            filename_prefix="FG INVENTORY REPORT_",
            expected_header="Category",
            min_size=1,
            min_rows=1,
            scan_windows=((time(10, 0, 0), time(10, 0, 2)),),
        )

        url = scan_cloudfront(spec, date(2026, 9, 7))

        self.assertEqual(
            url,
            "https://example.test/new-folder/"
            "FG%20INVENTORY%20REPORT_07092026100002.csv",
        )

    @patch("source_fetcher._url_exists")
    def test_scan_checks_rotated_folders_before_older_time_batches(self, exists) -> None:
        calls: list[str] = []

        def available(url: str) -> bool:
            calls.append(url)
            return "/active-folder/" in url and url.endswith("30092026100130.csv")

        exists.side_effect = available
        spec = ReportSpec(
            key="fg",
            label="FG INVENTORY REPORT",
            base_urls=(
                "https://example.test/inactive-folder/",
                "https://example.test/active-folder/",
            ),
            encoded_prefix="FG%20INVENTORY%20REPORT_",
            filename_prefix="FG INVENTORY REPORT_",
            expected_header="Category",
            min_size=1,
            min_rows=1,
            scan_windows=((time(10, 0), time(10, 2)),),
        )

        url = scan_cloudfront(spec, date(2026, 9, 30))

        self.assertIn("/active-folder/", url)
        self.assertIn("30092026100130", url)
        self.assertFalse(
            any(
                "/inactive-folder/" in requested
                and "30092026100000" in requested
                for requested in calls
            )
        )

    @patch("source_fetcher.fetch_channel_sales_public_sheet")
    @patch("source_fetcher.fetch_channel_sales_attachment")
    @patch("source_fetcher.download_and_verify")
    @patch("source_fetcher._scan_cloudfront_candidates")
    @patch("source_fetcher.gmail_export_urls", return_value={})
    def test_optional_previous_evening_sales_failure_does_not_block_inventory(
        self,
        gmail_urls,
        scan,
        download,
        channel_sales,
        public_sheet,
    ) -> None:
        scan.return_value = ["https://example.test/source.csv"]
        download.side_effect = [
            (Path("fg.csv"), {"file": "fg.csv"}),
            (Path("shelf.csv"), {"file": "shelf.csv"}),
            (Path("orders.csv"), {"file": "orders.csv"}),
        ]
        channel_sales.side_effect = RuntimeError("Gmail OAuth is required")
        public_sheet.side_effect = RuntimeError("Google Sheet unavailable")

        paths, evidence = fetch_current_sources(
            date(2026, 9, 30),
            Path("work"),
            include_channel_sales=True,
            channel_sales_lookback_days=1,
            require_channel_sales=False,
        )

        self.assertEqual(set(paths), {"fg", "shelfwise", "sale_orders"})
        self.assertEqual(evidence["channel_sales_lookup"]["status"], "unavailable")
        channel_sales.assert_called_once_with(
            date(2026, 9, 30),
            Path("work"),
            lookback_days=1,
        )
        public_sheet.assert_called_once_with(
            date(2026, 9, 30),
            Path("work"),
            lookback_days=1,
        )

    @patch("source_fetcher.fetch_channel_sales_public_sheet")
    @patch("source_fetcher.fetch_channel_sales_attachment")
    @patch("source_fetcher.download_and_verify")
    @patch("source_fetcher._scan_cloudfront_candidates")
    @patch("source_fetcher.gmail_export_urls", return_value={})
    def test_public_sheet_refreshes_sales_when_gmail_oauth_is_missing(
        self,
        gmail_urls,
        scan,
        download,
        channel_sales,
        public_sheet,
    ) -> None:
        scan.return_value = ["https://example.test/source.csv"]
        download.side_effect = [
            (Path("fg.csv"), {"file": "fg.csv"}),
            (Path("shelf.csv"), {"file": "shelf.csv"}),
            (Path("orders.csv"), {"file": "orders.csv"}),
        ]
        channel_sales.side_effect = RuntimeError("Gmail OAuth is required")
        public_sheet.return_value = (
            Path("Channel Sales Tracker Dump_2026-09-29.xlsx"),
            {
                "file": "Channel Sales Tracker Dump_2026-09-29.xlsx",
                "latest_order_date": "2026-09-29",
                "discovery": "Google Sheets direct XLSX export",
            },
        )

        paths, evidence = fetch_current_sources(
            date(2026, 9, 30),
            Path("work"),
            include_channel_sales=True,
            channel_sales_lookback_days=1,
            require_channel_sales=False,
        )

        self.assertIn("channel_sales", paths)
        self.assertEqual(
            evidence["channel_sales"]["discovery"],
            "Google Sheets direct XLSX export",
        )
        self.assertIn("Gmail OAuth is required", evidence["channel_sales"]["gmail_warning"])

    def test_sale_order_gate_rejects_later_part_brand_export(self) -> None:
        spec = replace(REPORTS[2], min_size=1, min_rows=1)
        self.assertIn("14122026101303", _stamps(date(2026, 12, 14), spec.scan_windows))
        with tempfile.TemporaryDirectory() as directory:
            late = Path(directory) / "Copy of Sale Orders_14122026105359.csv"
            early = Path(directory) / "Copy of Sale Orders_14122026101303.csv"
            header = "Display Order Code,Item Type Brand\n"
            late.write_text(header + "1,Little Joys\n", encoding="utf-8")
            early.write_text(header + "1,Little Joys\n2,OWN\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "no OWN brand rows"):
                verify_csv(late, spec, date(2026, 12, 14))
            self.assertEqual(verify_csv(early, spec, date(2026, 12, 14))["file"], early.name)

    @patch("source_fetcher.requests.get")
    @patch("source_fetcher._gmail_access_token", return_value="mock-token")
    def test_gmail_uses_ist_day_and_keeps_only_successful_candidates(self, token, get) -> None:
        def response(data):
            result = Mock()
            result.json.return_value = data
            return result

        def message(stamp, status):
            body = f"<p>Status : <b>{status}</b></p><a href=\"https://dawxwb4zstkgp.cloudfront.net/f/Copy%20of%20Sale%20Orders_{stamp}.csv\">Export</a>"
            return response({"payload": {"body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}})

        get.side_effect = [
            response({"messages": [{"id": str(n)} for n in range(4)]}),
            message("14122026101303", "SUCCESSFUL"),
            message("14122026105359", "SUCCESSFUL"),
            message("14122026111959", "FAILED"),
            message("13122026105359", "SUCCESSFUL"),
        ]
        urls = gmail_export_urls(date(2026, 12, 14))["sale_orders"]
        self.assertEqual(
            [url[-18:] for url in urls],
            ["14122026105359.csv", "14122026101303.csv"],
        )
        q = get.call_args_list[0].kwargs["params"]["q"]
        self.assertIn(f"after:{int(datetime(2026, 12, 14, tzinfo=IST).timestamp())}", q)
        self.assertIn(f"before:{int(datetime(2026, 12, 15, tzinfo=IST).timestamp())}", q)

    @patch("source_fetcher.download_and_verify")
    @patch("source_fetcher._scan_cloudfront_candidates")
    @patch("source_fetcher.gmail_export_urls")
    def test_rejected_newest_gmail_export_does_not_hide_complete_same_day_export(
        self, gmail_urls, scan, download
    ):
        old = "https://example.test/Copy%20of%20Sale%20Orders_14122026101303.csv"
        late = "https://example.test/Copy%20of%20Sale%20Orders_14122026105359.csv"
        def unexpected_scan():
            self.fail("The exact Gmail candidates should be tried before probing CloudFront.")
            yield ""

        scan.side_effect = lambda *args: unexpected_scan()
        gmail_urls.return_value = {"fg": ["https://example.test/f.csv"],
                                  "shelfwise": ["https://example.test/s.csv"],
                                  "sale_orders": [late, old]}
        download.side_effect = [
            (Path("fg.csv"), {}), (Path("shelf.csv"), {}),
            ValueError("no OWN brand rows"), (Path("complete.csv"), {}),
        ]
        paths, evidence = fetch_current_sources(date(2026, 12, 14), Path("work"))
        self.assertEqual(paths["sale_orders"], Path("complete.csv"))
        self.assertEqual(download.call_args.args[0], old)
        self.assertEqual(evidence["sale_orders"]["discovery"], "Gmail exact export URL")
        self.assertIn("no OWN brand rows", evidence["sale_orders"]["rejected_candidates"][0])

    @patch("source_fetcher.download_and_verify", return_value=(Path("verified.csv"), {}))
    @patch("source_fetcher._scan_cloudfront_candidates", return_value=["https://example.test/source"])
    @patch("source_fetcher.gmail_export_urls", side_effect=requests.HTTPError("OAuth unavailable"))
    def test_expired_gmail_oauth_uses_approved_exact_date_scan(self, *mocks):
        paths, evidence = fetch_current_sources(date(2026, 12, 14), Path("work"))
        self.assertEqual(set(paths), {"fg", "shelfwise", "sale_orders"})
        self.assertEqual(evidence["fg"]["gmail_lookup_warning"], "HTTPError")


if __name__ == "__main__":
    unittest.main()
