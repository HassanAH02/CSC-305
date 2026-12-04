Desktop builds of the Smart University Resource Optimizer (CSC 305, Group 5MA2 Team 6).

## Which file do I need?

| Computer | File |
|---|---|
| Mac with Apple Silicon (M1, M2, M3, M4 and newer) | `ResourceOptimizer-<version>-macos-arm64.dmg` |
| Mac with an Intel processor | `ResourceOptimizer-<version>-macos-x86_64.dmg` |
| Ubuntu, Debian, Linux Mint | `resource-optimizer_<version>_amd64.deb` |
| Any other 64-bit Linux | `resource-optimizer-<version>-linux-amd64.tar.gz` |

Not sure which Mac you have? Apple menu > **About This Mac**: "Chip: Apple M…" means Apple Silicon, "Processor: Intel" means Intel.

## Install

**macOS:** open the `.dmg` and drag the app into **Applications**. The app is not signed with an Apple Developer ID, so the first time you open it macOS says it can't verify the app. Click **Done**, then go to **System Settings > Privacy & Security**, scroll down and click **Open Anyway** next to the app's name, and confirm. You only need to do this once.

**Ubuntu / Debian:** `sudo apt install ./resource-optimizer_<version>_amd64.deb`, then open **Smart University Resource Optimizer** from the app menu, or run `resource-optimizer`.

**Other Linux:** `tar -xzf resource-optimizer-<version>-linux-amd64.tar.gz` and run `./resource-optimizer/resource-optimizer`.

On first start the app asks you to create the administrator account. Your data is kept in `~/.smart_university_optimizer/`.
