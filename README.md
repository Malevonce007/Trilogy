# Trilogy

Small apps for Windows 10 and 11 that help keep your laptop or PC running well, and make everyday media jobs and browsing easy.

| App | What it does |
| --- | --- |
| [**Trilogy**](Trilogy/README.md) | Frees up RAM, clears out junk files and leftover folders from coding projects, runs TRIM on SSDs, and turns off the things that make Windows feel heavy. |
| [**TrilogyCH**](TrilogyCH/README.md) | Checks the health of your SSDs, hard disks and RAM, estimates how long your SSD should last, and shows drive temperatures. It only reads, it never changes anything. |
| [**TrilogyMD**](TrilogyMD/README.md) | Downloads video and audio from a link, and converts, compresses (for example to fit WhatsApp or Discord) and trims your own files. Just drag them in. |
| [**TrilogyWB**](TrilogyWB/README.md) | A light web browser that looks like Chrome, made for watching videos and everyday browsing, with ads blocked and one-press shortcuts. |

## Getting them

1. Open the **Releases** page on the right side of this page.
2. Download `Trilogy.exe`, `TrilogyCH.exe`, `TrilogyMD.exe`, `TrilogyWB.exe`, or whichever you want, from the latest release.
3. Double-click the file you downloaded. There's nothing to install.

If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**. That's normal for small apps that don't have a paid digital signature.

How to use each app, and how to build it yourself from the code, is in its own guide:

- [Trilogy guide](Trilogy/README.md)
- [TrilogyCH guide](TrilogyCH/README.md)
- [TrilogyMD guide](TrilogyMD/README.md)
- [TrilogyWB guide](TrilogyWB/README.md)

## What's in this repo

- `Trilogy/`: the code for Trilogy.
- `TrilogyCH/`: the code for TrilogyCH.
- `TrilogyMD/`: the code for TrilogyMD.
- `TrilogyWB/`: the code for TrilogyWB.
- `.github/workflows/build.yml`: every time the code changes, GitHub tests every app on Windows and builds their .exe files.

## License

MIT, see [LICENSE](LICENSE).
