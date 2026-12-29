# LEGO Sorter

A home app for sorting a big mixed box of LEGO. Photograph a handful of parts and see what each one is and where it goes: a drawer compartment or the bag of a specific set.
It runs on your own computer. The phone only shows the page and sends photos.

The interface is in Russian.

## What it does

- Recognises 10–15 loose parts in one photo, or a single part in front of the live camera.
- Suggests a place for each part, either by kind (chest of drawers and small-part trays) or straight into sets.
- Tracks found and missing parts for every set. On a computer the list looks like the parts page of a paper instruction booklet.
- Learns from your answers.
- Keeps a record of what each set cost and what it was sold for, or that it was given away. Amounts are stored in Polish złoty and can be shown in rubles, dollars or euros at the average rate of that year.

## Getting started

You need Windows, Python 3.12 and two recognition models that are not included in this repository:
`rembg\isnet-general-use.onnx` and `dinov2-small\model.onnx`.
Put the path to the folder that contains them in the `LEGO_MODELS` environment variable. Without it the app looks in `D:\a1exymoroz\Ai models`.

1. Double-click `start.bat`. The first run installs the Python packages and downloads the set catalogue.
2. On your phone, open the address shown in the console window. The phone must be on the same Wi-Fi network.
3. If Windows asks about network access for Python, allow it.

There is no password: anyone on your Wi-Fi can open the page. The app is meant for home use only, so do not expose it to the internet.

`start-dev.bat` does the same, but restarts the app and reloads the page when the code changes. Do not run both at once.

## If the phone cannot open the page

- Check that the phone is on the same Wi-Fi. Mobile data, a guest network or a VPN will not work.
- Check that the console window is open and the computer is awake.
- In Windows Security, open Firewall, then "Allow an app through firewall", and make sure `python.exe` is allowed.

## Live camera

Phones only turn the camera on for a secure address, so the app also listens on port 8071 with a certificate it creates itself, using `openssl` from Git.
The phone does not know this certificate and warns you once. Check that the address is your computer, then accept.

## Learning

When you pick the right picture and confirm it, the app remembers how that part looks in your photos.
After six different parts it also adapts to your phone and lighting. All of this happens on your computer.

## Help from Claude (optional)

If Claude Code is installed and signed in (`claude auth login`), a button on the page can ask Claude about uncertain parts.
Only the cropped parts are sent, not the whole photo. Claude makes mistakes too, so compare the pictures before you put a part away.

## Your data

Everything personal stays in the `data` folder, which is not part of this repository.

- `data/my.db`: your sets, found parts, prices and what the app has learned. Back this file up.
- `data/photos`: photos of parts with your answers.
- `data/shots`: the last 100 photos.
- `data/rb.db`: the set catalogue. To update it, delete the file and restart the app.

## Tests

```
.venv\Scripts\python -X utf8 test_server.py
```

## Credits and license

Set data and pictures come from [Rebrickable](https://rebrickable.com), and the database build from [rb.db](https://github.com/ojuuji/rb.db).
LEGO® is a trademark of the LEGO Group, which does not sponsor or endorse this project.

The code is released under the [MIT License](LICENSE). The catalogue, pictures and models are covered by their authors' terms.
