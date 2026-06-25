---
name: notebooklm-ppt-studio
description: "Generate Chinese NotebookLM slide decks from pasted text through a local visual HTML interface."
description_zh: "NotebookLM PPT 可视化生成器：粘贴文本，填写演示文稿描述，固定中文输出并下载 PPTX/PDF。"
version: 1.0.0
allowed-tools: Read,Write,Bash
---

# NotebookLM PPT Studio

Use when the user wants a visual local page for creating NotebookLM presentations from pasted text.

## What This Skill Provides

- A local HTML interface at `assets/notebooklm-ppt.html`.
- A local Python server at `scripts/server.py`.
- Fixed output language: Simplified Chinese (`zh_Hans`).
- Artifact type: NotebookLM `slide-deck`.
- Downloads both `pptx` and `pdf`.

## User Inputs

- Source text: the pasted article, script, notes, or outline.
- Presentation description: labeled exactly `请描述你想要创建的演示文稿`.
- Output save location: defaults to `D:\桌面\视频材料\ppt`.
- Format: `detailed` or `presenter`.
- Length: `default` or `short`.

## Workflow

1. Start the visual app:
   ```powershell
   cd .\notebooklm-ppt-studio
   python .\scripts\server.py
   ```
2. Open the printed local URL in a browser.
3. Paste source text and fill the presentation description.
4. Click generate.
5. The server will:
   - check NotebookLM authentication,
   - create a new notebook,
   - set language to `zh_Hans`,
   - add the pasted text as a source,
   - generate a `slide-deck`,
   - download `pptx` and `pdf`.

## Requirements

- Python 3.10+.
- `notebooklm-py` installed.
- Playwright browser runtime installed for login.
- Existing NotebookLM login. If auth fails, run:
  ```powershell
  C:\Python314\Scripts\notebooklm.exe login
  ```

## Output

Generated files are saved under the UI's `输出保存位置`; by default:

```text
D:\桌面\视频材料\ppt\<slug>-<timestamp>\
```

The UI displays clickable local file paths after generation.
