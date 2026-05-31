# MinerU Batch Markdown Exporter

Windows desktop helper for exporting Markdown files from MinerU batch conversions.

## What It Solves

MinerU can batch-convert documents, but each result is placed in a separate generated folder and the Markdown filename no longer matches the original document. This tool keeps the workflow simple:

- Drag files or a folder into the app.
- Convert each supported document with `mineru-open-api extract -f md`.
- Write the Markdown file back to the original document folder.
- Restore the original filename, for example `paper.pdf` -> `paper.md`.
- If a Markdown file already exists, write `paper_mineru.md`, then `paper_mineru_2.md`, and so on.

Supported inputs: PDF, images, DOC/DOCX, PPT/PPTX, XLS/XLSX, HTML.

## Packaged CLI

The Windows release bundles the official `mineru-open-api` Windows x64 binary, so end users do not need to install the npm package separately. The bundled CLI is from the Apache-2.0 licensed `mineru-open-api` package published by MinerU/OpenDataLab.

When running from source, the app uses the bundled binary under `vendor/mineru-open-api/win-x64/` when present, then falls back to `mineru-open-api` on `PATH`.

## API Key

Do not commit your API key.

The app reads the token in this order:

1. `MINERU_TOKEN` environment variable
2. `MinerU_APIKey.txt` next to the script or exe
3. `MinerU_APIKey.txt` in parent folders used by the local build layout
4. `MinerU_APIKey.txt` in the current working directory

For the packaged exe, place `MinerU_APIKey.txt` beside the exe, or set `MINERU_TOKEN`.

You can also click **设置/更新 Token** inside the app. If no token is configured, or MinerU returns an authentication error, the app will remind you to update it and show the token page:

https://mineru.net/apiManage/token

## Requirements

- Windows
- MinerU API token

## Run From Source

```powershell
python -m pip install tkinterdnd2
python mineru_batch_md_exporter.py
```

## Build Exe

```powershell
python -m pip install pyinstaller tkinterdnd2
python -m PyInstaller --noconfirm --windowed --name "MinerU Batch Markdown Exporter" --collect-all tkinterdnd2 --add-binary "vendor/mineru-open-api/win-x64/mineru-open-api.exe;vendor/mineru-open-api/win-x64" mineru_batch_md_exporter.py
```

The exe will be created under `dist/MinerU Batch Markdown Exporter/`.

Quick package check:

```powershell
& ".\dist\MinerU Batch Markdown Exporter\MinerU Batch Markdown Exporter.exe" --self-test
```

## Publish Notes

Safe to publish on GitHub as source code, but do not publish:

- `MinerU_APIKey.txt`
- `.env`
- local reference documents
- personal test documents
- build outputs that contain local/private files

For end users, publish the packaged folder from `dist/` as a GitHub Release asset, not as source code.
