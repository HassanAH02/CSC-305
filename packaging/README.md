# Desktop builds (macOS and Linux)

GitHub Actions (`.github/workflows/build-desktop.yml`) builds the app on every push
to `main`, on pull requests, and on demand (Actions tab > **Build desktop apps** >
**Run workflow**). Download the builds from the run's **Artifacts** section:

| Artifact | Contents |
|---|---|
| `resource-optimizer-macos-arm64` | `.dmg` for Apple Silicon Macs (M1 and newer) |
| `resource-optimizer-macos-x64` | `.dmg` for Intel Macs |
| `resource-optimizer-linux-x64` | `.deb` (Ubuntu/Debian) and a portable `.tar.gz` |

Pushing a tag such as `v1.0.0` also attaches the files to a GitHub Release.

Each build runs the app's built-in self-test on the frozen binary before it is uploaded.

## Installing

**macOS:** open the `.dmg` and drag the app to Applications. The app is not signed
with an Apple Developer ID, so the first time, right-click the app and choose
**Open** (or go to System Settings > Privacy & Security > **Open Anyway**).

**Ubuntu/Debian:** `sudo apt install ./resource-optimizer_<version>_amd64.deb`, then
start it from the app menu or run `resource-optimizer`.

**Other Linux:** extract the `.tar.gz` and run `resource-optimizer/resource-optimizer`.

The app keeps its database in a per-user folder, so it never writes next to the program.

## Building locally

```bash
python3 -m pip install pyinstaller
bash packaging/scripts/build_linux.sh   # on Linux  -> dist/release/
bash packaging/scripts/build_macos.sh   # on macOS  -> dist/release/
```

## Files

* `launcher.py`: entry point for the frozen app. Uses `app/__main__.py` when the
  package exists, otherwise the single-file prototype from `files.zip`.
* `app.spec`: PyInstaller spec (folder build on Linux, `.app` bundle on macOS).
* `scripts/prepare_source.sh`: stages the source in `build/src`.
* `linux/`: desktop menu entry and icon used by the `.deb`.
