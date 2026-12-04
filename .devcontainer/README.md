# Run the app in your browser (GitHub Codespaces)

This codespace starts the Smart University Resource Optimizer automatically on a
small Linux desktop that you open in a browser tab. Nothing to install.

1. Wait for the codespace to finish building (first time: about 2 to 4 minutes).
2. Open the **Ports** tab at the bottom and click the globe icon next to
   **Desktop (app)** (port 6080). It may open by itself.
3. On the noVNC page, click **Connect**. No password is needed.
4. The app window is already open. Double-click its title bar to maximise it.
   Tip: in the noVNC side menu, *Settings > Scaling mode > Local scaling* fits
   the desktop to your browser window.

If you close the app window, it reopens after a few seconds.

Useful commands in the codespace terminal:

```
bash .devcontainer/start-app.sh   # start the app if it is not running
tail -f /tmp/suro-app.log         # see the app's output
python -m app --self-test         # headless check
python -m pytest                  # full test suite
```

The app's database is stored inside the codespace
(`~/.smart_university_optimizer/optimizer.db`). It survives stopping and
restarting the codespace, but is lost when the codespace is deleted.
