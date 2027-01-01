# OC Tunneled Spaghetti

[OC Spaghetti](https://github.com/pappicio/oc-spaghetti) for the **SBC** (Raspberry, Radxa, Orange Pi...) of a Creator 5 with
OpenCreator: it watches the camera of the printer during a print and pauses, cancels or alerts when the print fails
("spaghetti", detached parts). In Python: **nothing runs on the printer**, no cloud, nothing to compile.

> **Disclaimer:** use this plugin at your own risk. It can miss failed prints, and it can warn about, pause or cancel
> good ones. It is not a safety device: do not rely on it to prevent fire, damage or injury, and do not leave the
> printer unattended because of it. The author takes no responsibility for any damage to the printer, to prints, to
> property or to people, caused by using it or by its not working.
>
> This plugin is provided "as is", without warranty of any kind, express or implied. Whoever installs or uses it does so entirely at
> their own risk and under their own full responsibility. To the maximum extent permitted by law, the author accepts no
> liability of any kind for any damage, loss or injury, direct or indirect, to the printer, to prints, to property, to data or
> to people, arising from installing it, using it or not being able to use it. By installing it you accept these terms.

Same page, same settings and same [PrintGuard](https://github.com/oliverbravery/PrintGuard) models as the version for the
printer, with the same scores.

## Printer or SBC?

| Where | Plugin |
|---|---|
| **SBC** (this one, in Python) | `oc-plugin install https://github.com/pappicio/oc-tunneled-spaghetti` |
| **Printer** (native C) | `oc-plugin install https://github.com/pappicio/oc-spaghetti` |

**Only one of the two is installed.** If the printer already has its own, this installer says so and stops. To move here: run it
once (it **copies the settings** of the one on the printer), remove that one on the printer, run it again.

It works in **tunneled and in SoC mode**, as long as the SBC is on. Creator 5 AI (`sep-ai`) watches the same camera: if it is on the
printer, the installer stops.

## Install

On the SBC, as your normal user (for example `pi`), with Python 3.9 or newer:

    oc-plugin install https://github.com/pappicio/oc-tunneled-spaghetti

It downloads [NCNN](https://github.com/Tencent/ncnn), numpy and Pillow, ready-made (about 30 MB), in an environment of its own,
`~/oc_spaghetti_venv`, and there the two models (23 MB, checked with their SHA-256), with the progress on the screen. On 32 bit systems numpy and Pillow come from `apt`: `sudo` may ask your password.

Then open `http://<SBC IP>:8793/` (also in the Mainsail menu, "OC Spaghetti"). Start with the action "Alert only", check
the history on a few prints, then choose pause or cancel. Remove it with `oc-plugin remove oc-tunneled-spaghetti`: settings and
photos stay in `~/printer_data/oc_spaghetti_data`.

## How much it uses

- **Memory**: about 15 MB always, and about 130 MB more **only while a print is watched**: the detector is a separate process that
  ends 30 seconds after the print.
- **Processor**: one core at most, at the lowest priority, so Klipper always comes first. The time for each frame is in the page
  (`infer`): if it is close to the interval between two frames, choose the **Light** model or a longer interval.

## Alerts

They go through OpenCreator Notifier (Telegram, Discord, ntfy, Home Assistant... 15 services), with the photo of the alarm. It is
looked for at every message: [oc-tunneled-notifier](https://github.com/pappicio/oc-tunneled-notifier) on the SBC, else
[opencreator_notifier](https://github.com/pappicio/opencreator_notifier) on the printer. Without it everything else works: the pause
never goes through the notifier.

The camera is `http://<printer IP>:8080/?action=snapshot`; it can be changed in the page.

Like every vision model it can miss failures and give false alarms. **It does not replace watching your printer.**

## On the touchscreen

With [HappyScreen](https://opencreatorcfw.github.io/happyscreen/) 0.8.0 or newer the printer's touchscreen can have a **Spaghetti**
page. Turn on **Add to HappyScreen** in the web page and tick what you want there; it is saved at once. It is off until you want it.
On the screen: **Settings**, **HappyPlugins**, or hold a widget on the home screen and add **Spaghetti**.

- It can show the risk of now and the last alert, switch detection on and off (always, or for this print only), resume a paused
  print (two taps), test the picture of now and send a test notification.
- The choice is kept on the printer, so it is the same for this plugin and for oc-spaghetti.
- The page talks with this plugin through Moonraker, never through Klipper, and only while it is open. The API Server of the printer
  (1.25.0 or newer) puts it there and takes it away.

## Files

| | |
|---|---|
| `app/oc_spaghetti.py` | the service: printer, camera, alarms, page (standard library) |
| `app/detector.py` | the model, in its own process |
| `app/screen.py`, `app/happypage.py`, `app/happyscreen.py` | the page on the touchscreen of the printer |
| `app/notifier.py` | finds the notifier and sends the alerts |
| `scripts/libraries.sh` | the Python environment |
| `tests/run.py` | the whole service against a fake printer, camera and notifier |

## What it installs or checks

The OpenCreator plugins work together, so installing or updating any of them checks that these are present on both
machines, and installs the missing ones:

| Machine | Plugin | What it is for |
|---|---|---|
| Creator 5 | [api-server](https://github.com/pappicio/api-server) | dashboard of the Creator, SoC / tunneled switch, sync with the SBC |
| SBC | [oc-tunneled-mode-monitor](https://github.com/pappicio/oc-tunneled-mode-monitor) | dashboard of the SBC, SoC / tunneled switch, sync with the Creator |

The two machines find each other with OpenCreator's own link ([oc-plugin link](https://opencreatorcfw.github.io/cfw/rpi-klipper/link/)): mDNS is not needed any more. The plugins opencreator-mdns and oc-tunneled-mdns are removed when all the plugins on both machines are up to date.

For itself, this plugin also installs or checks:

- NCNN, numpy and Pillow in `~/oc_spaghetti_venv` (removed with the plugin)
- the Mainsail menu entry of the SBC
- if you turn it on, its page on the touchscreen of the printer (removed with the plugin)

- After `oc-plugin link` nothing asks for a password. Without the link the installer asks user, SSH port and password of the
  other machine; the password goes to `ssh` only and is not stored.
- **An update asks nothing** when everything is there. During a print nothing is installed on the other machine.
- **Uninstalling** removes only this plugin, never the ones in the table.

## License

AGPL-3.0-only (LICENSE). Models: PrintGuard Standard and Light, Copyright (C) 2026 Oliver Bravery,
https://github.com/oliverbravery/PrintGuard, AGPL-3.0-only with attribution (models/LICENSE-PrintGuard.md); the weights are unmodified,
only converted from ONNX to NCNN. NCNN by Tencent, BSD 3-Clause (licenses/LICENSE-ncnn.txt). See NOTICE.
