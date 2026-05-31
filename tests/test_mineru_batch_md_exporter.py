import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mineru_batch_md_exporter as app


class MinerUDragToMdTests(unittest.TestCase):
    def test_discover_files_accepts_files_and_non_recursive_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "paper.pdf"
            pdf.write_text("x", encoding="utf-8")
            unsupported = root / "notes.txt"
            unsupported.write_text("x", encoding="utf-8")
            child = root / "child"
            child.mkdir()
            nested_pdf = child / "nested.pdf"
            nested_pdf.write_text("x", encoding="utf-8")

            files, skipped = app.discover_files([root])

            self.assertEqual(files, [pdf])
            self.assertEqual(skipped, [(unsupported, "不支持的文件类型")])

    def test_next_markdown_path_uses_original_name_then_suffixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "报告 文件.pdf"
            source.write_text("x", encoding="utf-8")

            self.assertEqual(app.next_markdown_path(source), root / "报告 文件.md")
            (root / "报告 文件.md").write_text("old", encoding="utf-8")
            self.assertEqual(app.next_markdown_path(source), root / "报告 文件_mineru.md")
            (root / "报告 文件_mineru.md").write_text("old", encoding="utf-8")
            self.assertEqual(app.next_markdown_path(source), root / "报告 文件_mineru_2.md")

    def test_read_api_token_prefers_environment(self):
        old = os.environ.get("MINERU_TOKEN")
        os.environ["MINERU_TOKEN"] = "env-token"
        try:
            token, source = app.read_api_token()
        finally:
            if old is None:
                os.environ.pop("MINERU_TOKEN", None)
            else:
                os.environ["MINERU_TOKEN"] = old

        self.assertEqual(token, "env-token")
        self.assertEqual(source, "MINERU_TOKEN")

    def test_read_api_token_from_file(self):
        old = os.environ.pop("MINERU_TOKEN", None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                script_dir = root / "app"
                cwd = root / "cwd"
                script_dir.mkdir()
                cwd.mkdir()
                token_file = script_dir / "MinerU_APIKey.txt"
                token_file.write_text("\n  file-token  \n", encoding="utf-8")

                token, source = app.read_api_token(app.AppPaths(script_dir=script_dir, cwd=cwd))

                self.assertEqual(token, "file-token")
                self.assertEqual(source, str(token_file))
        finally:
            if old is not None:
                os.environ["MINERU_TOKEN"] = old

    def test_write_api_token_to_script_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script_dir = root / "app"
            cwd = root / "cwd"
            script_dir.mkdir()
            cwd.mkdir()

            target = app.write_api_token(" new-token ", app.AppPaths(script_dir=script_dir, cwd=cwd))

            self.assertEqual(target, script_dir / app.TOKEN_FILENAME)
            self.assertEqual(target.read_text(encoding="utf-8"), "new-token\n")

    def test_find_cli_prefers_bundled_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundled = root / app.BUNDLED_CLI_RELATIVE
            bundled.parent.mkdir(parents=True)
            bundled.write_text("fake", encoding="utf-8")

            with mock.patch.object(app, "resource_dir", return_value=root), mock.patch.object(
                app, "app_paths", return_value=app.AppPaths(script_dir=root / "app", cwd=root)
            ), mock.patch.object(app.shutil, "which", return_value="system-cli"):
                self.assertEqual(app.find_cli(), str(bundled))

    def test_build_command_hides_token_and_adds_ocr_only_when_requested(self):
        source = Path("demo.pdf")

        without_ocr = app.build_command(source, ocr=False)
        with_ocr = app.build_command(source, ocr=True)
        with_cli_path = app.build_command(source, ocr=False, cli_path=r"C:\bin\mineru-open-api.CMD")

        self.assertNotIn("--token", without_ocr)
        self.assertNotIn("--ocr", without_ocr)
        self.assertIn("--ocr", with_ocr)
        self.assertEqual(without_ocr[:4], [app.CLI_NAME, "extract", str(source), "-f"])
        self.assertEqual(with_cli_path[0], r"C:\bin\mineru-open-api.CMD")

    def test_convert_file_writes_stdout_markdown_to_original_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "demo.pdf"
            source.write_text("x", encoding="utf-8")
            completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="# Demo\n", stderr="")

            with mock.patch.object(app, "find_cli", return_value="mineru-open-api"), mock.patch.object(
                app, "_run_mineru", return_value=completed
            ):
                result = app.convert_file(source, token="secret", ocr=False)

            self.assertTrue(result.ok)
            self.assertEqual(result.output_path, Path(tmp) / "demo.md")
            self.assertEqual((Path(tmp) / "demo.md").read_text(encoding="utf-8"), "# Demo\n")

    def test_convert_file_does_not_write_empty_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "demo.pdf"
            source.write_text("x", encoding="utf-8")
            completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

            with mock.patch.object(app, "find_cli", return_value="mineru-open-api"), mock.patch.object(
                app, "_run_mineru", return_value=completed
            ):
                result = app.convert_file(source, token="secret", ocr=False)

            self.assertFalse(result.ok)
            self.assertFalse((Path(tmp) / "demo.md").exists())

    def test_retry_after_parsing(self):
        self.assertTrue(app._should_retry('{"retry_after": 12}'))
        self.assertEqual(app._retry_after_seconds('{"retry_after": 12}'), 12)
        self.assertEqual(app._retry_after_seconds("retry after 8"), 8)

    def test_token_error_detection(self):
        self.assertTrue(app._looks_like_token_error("401 unauthorized: invalid token"))
        self.assertTrue(app._looks_like_token_error("403 forbidden"))
        self.assertFalse(app._looks_like_token_error("file format not supported"))


if __name__ == "__main__":
    unittest.main()
