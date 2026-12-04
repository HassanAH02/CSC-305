# Desktop builds (macOS and Linux)

**To download the app, go to [Releases](https://github.com/HassanAH02/CSC-305/releases/latest).**

GitHub Actions (`.github/workflows/build-desktop.yml`) builds the app on every push
to `main`, on pull requests, and on demand (Actions tab > **Build desktop apps** >
**Run workflow**). Each run also keeps the builds in its **Artifacts** section:

| Artifact | Contents |
|---|---|
| `resource-optimizer-macos-arm64` | `.dmg` for Apple Silicon Macs (M1 and newer) |
| `resource-optimizer-macos-x64` | `.dmg` for Intel Macs |
| `resource-optimizer-linux-x64` | `.deb` (Ubuntu/Debian) and a portable `.tar.gz` |

**Releases are published automatically.** When `main` builds a version from
`pyproject.toml` that has no release yet, the workflow creates release `v<version>` with
the `.dmg`, `.deb` and `.tar.gz` attached. To publish a new release, raise `version` in
`pyproject.toml` (and `app/__init__.py`). Pushing a tag such as `v1.2.0` also works and
creates or updates that tag's release.

Each build runs the app's built-in self-test on the frozen binary before it is uploaded.

## Installing

**macOS:** open the `.dmg` and drag the app to Applications. The app is not signed
with an Apple Developer ID, so the first time macOS says it can't verify the app.
Click **Done**, then go to **System Settings > Privacy & Security** and click
**Open Anyway** next to the app's name.

**Ubuntu/Debian:** `sudo apt install ./resource-optimizer_<version>_amd64.deb`, then
start it from the app menu or run `resource-optimizer`.

**Other Linux:** extract the `.tar.gz` and run `resource-optimizer/resource-optimizer`.

The app keeps its database in `~/.smart_university_optimizer/`, so it never writes next to the program.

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
