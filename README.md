# windows-chronometer

Chronometer application for offline referee timing.

## Download a ready-made app

Every release ships portable builds, so there is nothing to install and no
Python, uv or git needed. Pick the file for your platform from the
[latest release](https://github.com/dchernykh1984/ChronometerPython/releases/latest):

| Platform | File |
| --- | --- |
| Windows (Intel/AMD) | `Chronometer-windows-x64.exe` |
| Windows (ARM) | `Chronometer-windows-arm64.exe` |
| macOS (Apple Silicon) | `Chronometer-macos-arm64.zip` |
| Linux (Intel/AMD) | `Chronometer-linux-x86_64` |
| Linux (ARM64) | `Chronometer-linux-aarch64` |

The builds are not code-signed, so every system needs a one-off nudge before the
first launch. Each step below is done once per download, not on every start.

### macOS

Only Apple Silicon (M1 and newer) is supported - there is no Intel build.

Unpack the archive, then clear the quarantine flag that macOS puts on downloaded
files:

```bash
xattr -dr com.apple.quarantine "/path/to/Chronometer.app"
```

After that the app opens with a normal double-click. Without it macOS refuses to
start the app, because it is unsigned.

The flag stays cleared. Copying or moving the app on the same Mac keeps it clear,
so there is no need to repeat this for every copy. It only comes back when the app
arrives from outside again: a fresh download, AirDrop, or unpacking a
newly downloaded archive.

Rather not use a terminal? Ctrl-click the app, choose **Open**, then **Open**
again in the dialog. macOS 15 Sequoia dropped that shortcut - there, go to System
Settings -> Privacy & Security, scroll down to the notice about the blocked app
and press **Open Anyway**.

### Windows

Run the `.exe` directly. SmartScreen warns that the publisher is unknown: choose
**More info**, then **Run anyway**.

### Linux

Make the file executable and run it:

```bash
chmod +x Chronometer-linux-x86_64
./Chronometer-linux-x86_64
```

This is a GUI application, so it needs a graphical session. If it fails to start
with an error about missing Qt libraries, install them:

```bash
sudo apt-get install -y libegl1 libgl1 libxkbcommon0 libxcb-cursor0
```

### Where to keep it

The program reads and writes its files (`data/groupsList.txt`, `data/http_config.txt`,
`data/sources.txt` and the start protocol `data/start.txt`) **next to itself**, so give
it a folder of its own rather than a shared downloads directory. On macOS the
files land next to the `.app` bundle, in the folder that contains it.

This is also how you run several events side by side: copy the folder per event,
and each copy keeps its own data. Copy it once the last marks are on the site: what
has not arrived yet goes from the copy too, whatever its files hold by then. A
symlink or a Finder alias will not work for that - it resolves back to the original,
so every "copy" would end up sharing one set of files. Use real copies.

### Light beam and timing chips

Crossings are typed by hand by default. The **Event source** group switches to a
light beam or to timing chips, through a small program the chronometer starts on
**Start** and stops on **Stop** or on exit. Its devices: **Beam boards** first, the
laser beam's boards, an RP2040-Zero or an ESP32-C3, over USB or Bluetooth (`beam/README.md`
says how to build, flash and set one up); then test devices ("Test beam", "Test chips",
replaying a chip reads file) and a command of your own; chip readers are listed as not
available yet.

- **Find boards** lists the boards around, on USB and on Bluetooth with their signal. A
  check picks a board, one or several: every break of every board picked is a cutoff of
  its own, nothing merged. The pick is kept, and read again at the next Start. **Blink**
  flashes the chosen board's LED 5 times, to tell which one it is.
- Every cutoff, by hand or by a device, is stamped on the computer's clock corrected to
  world time by NTP, asked of several servers every minute while the internet answers;
  the system's clock itself is never set. The line under the source says where the time
  comes from and how far it may be off, as `Clock: the internet, within 6 ms`. With no
  internet the last correction stays, how far it may be off growing; never measured, it
  is the system's time, `Clock: the system's, not checked`.

- **Beam records** says what a break is. A rider's cutoff: it comes in at the
  bottom slot with the number typed in Next, the slots above moving up, as a
  hand cutoff does; a number not typed in time goes into its slot later. A
  group's start: the first break after a group is chosen fills its time field,
  the breaks of its riders after it are no start, and **Save group** keeps it.
- A chip read becomes a crossing of the bib the start protocol gives that chip
  (its chips field, filled in by StartProtocolMaker). Reads of one bib less than the
  dead time apart (5 s, on the **Chips** tab) are one crossing, timed at the
  first read.
- **Download start protocol from the site** on the **Chips** tab replaces the
  start protocol file with the site's; nothing is downloaded otherwise.
- The **Crossings** tab adds, changes and deletes crossings; the file before
  each change is kept in `temp/`.
- Every read and break is also kept in a raw file next to the results file, and
  **Chip report** writes which chips were read how well.


## Setup

### 1. Download the project

Install Git if you don't have it:

- **macOS:** `brew install git`
- **Linux (Ubuntu / Debian):** `sudo apt install git`
- **Windows:** download from [git-scm.com](https://git-scm.com/downloads) and run the installer

Then clone the repository:

```bash
git clone https://github.com/dchernykh1984/WindowsChronometerPython.git
cd WindowsChronometerPython
```

All subsequent commands should be run from the `WindowsChronometerPython` folder.

### 2. Install Python 3.14

This project requires **Python 3.14**; `uv` installs a matching interpreter automatically, but you can also install it yourself as shown below.

**macOS**

```bash
brew install python@3.14
```

If you don't have Homebrew yet, install it first from [brew.sh](https://brew.sh).

**Linux (Ubuntu / Debian)**

The system `python3` package is usually not 3.14. Install it via the deadsnakes PPA:

```bash
sudo add-apt-repository ppa:deadsnakes/ppa
sudo apt update
sudo apt install python3.14 python3.14-venv
```

**Windows**

Download the **Python 3.14** installer from [python.org/downloads](https://www.python.org/downloads/) and run it. On the first screen, check **"Add Python to PATH"** before clicking Install.

Verify the installation in a terminal:

- **macOS / Linux:** `python3.14 --version`
- **Windows:** `py -3.14 --version`

The output should start with `Python 3.14`.

### 3. Install uv

**macOS / Linux**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Windows**

Open **PowerShell** and run:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Restart your terminal afterwards so `uv` is on your `PATH`.

### 4. Create virtual environment and install dependencies

```bash
uv sync
```

### 5. Set up pre-commit hooks

```bash
uv run pre-commit install
uv run pre-commit install --hook-type commit-msg
```

After that pre-commit hooks will run automatically on every commit.

To run all checks manually across all files:

```bash
uv run pre-commit run --all-files
```

## Running the application

```bash
uv run python -m app.main
```

> **Note:** use `-m app.main`, not `python app/main.py`. The `-m` flag adds the
> project root to `sys.path` so that the `app` package is importable.

## Contributing

Before requesting a review, make sure the CI pipeline passes on your pull request. Once the pipeline is green, request a review from [@dchernykh1984](https://github.com/dchernykh1984).
