# Troubleshooting

## Missing app virtual environment

Error:

```text
Missing app virtual environment. Run portable\setup.ps1 first.
```

Fix:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

## Missing Voicebox Runtime

Error:

```text
Missing voicebox-local-synthesis-no-env-deps
```

Fix one of these:

1. Place `voicebox-local-synthesis-no-env-deps` beside this project.
2. Set `VOICEBOX_PACKAGE_ROOT`.

```powershell
$env:VOICEBOX_PACKAGE_ROOT = "D:\voicebox-local-synthesis-no-env-deps"
```

## FFmpeg Not Found

Check:

```powershell
ffmpeg -version
ffprobe -version
```

Fix:

- install FFmpeg and add it to `PATH`
- or place it in the expected local runtime path

## Playwright Browser Missing

Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\setup.ps1
```

If your browser cache is intentionally kept outside Git, make sure `PLAYWRIGHT_BROWSERS_PATH` points to the local browser runtime when needed.

## Port Already In Use

Default ports:

```text
3851  main video workflow Web service
3847  Voicebox local page / gateway
```

Start the video workflow on another port:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 -Port 3861
```

## Remote Access Blocked

When using a host other than localhost, set an API key:

```powershell
powershell -ExecutionPolicy Bypass -File .\portable\start-web.ps1 `
  -NoBrowser `
  -HostAddress 0.0.0.0 `
  -ApiKey "replace-with-a-long-random-key"
```

Request header:

```text
X-API-Key: replace-with-a-long-random-key
```

## Publishing Does Not Execute

Real publishing is gated. Confirm that all safety conditions are intentionally set:

```powershell
$env:ONE_CLICK_ENABLE_REAL_PUBLISH = "1"
```

The workflow should remain blocked or preparation-only when the safety gate is not enabled.

## Generated Files Are Missing

Check:

```text
outputs/
```

Also inspect the JSON result from CLI or HTTP. Important fields:

```text
ok
output_directory
final_video
preview
runner_status
```

## Git Shows Generated Files

If Git shows outputs, cache files, runtime folders, or private data, stop before committing.

Check:

```powershell
git status
git add -n .
```

Then update `.gitignore` before running `git add .`.

