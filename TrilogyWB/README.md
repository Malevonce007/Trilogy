# TrilogyWB

TrilogyWB is a light web browser for Windows 10 and 11, made for watching videos and everyday browsing.
It looks and works like Chrome, but does less in the background so it stays light:

- **Ads blocked**: ads and trackers are blocked on every site with the same lists uBlock Origin uses
  (EasyList, EasyPrivacy, uBlock filters, ABPindo for Indonesian sites, Peter Lowe's list). On YouTube,
  ads are removed from the video data and any ad that still starts is skipped.
- **One-press shortcuts**: the start page has search buttons (Google, YouTube, Images, Wikipedia,
  Translate, Maps, Spotify, Netflix) and tiles for your favourite sites. Add, remove and drag them around.
- **Keywords in the address bar**: type `yt relaxing music` to search YouTube, `w rust` for Wikipedia,
  `maps coffee` for Google Maps. Anything that isn't an address is searched with Google (changeable).
- **Light on memory**: tabs you aren't looking at go to sleep (see below), tabs from last time only load
  when you click them, and Edge's background services are turned off.
- **Stays signed in**: sign in to YouTube, Netflix, Gmail, WhatsApp Web and so on once, and you stay
  signed in. TrilogyWB offers to save passwords and fills them in next time.
- **Your Chrome bookmarks**: import them in one click, or from an exported bookmarks file.
- Tabs, back/forward, bookmarks bar, Chrome's keyboard shortcuts, downloads, zoom, find on page (Ctrl+F)
  and full-screen video.

It is a member of the Trilogy family. Under the hood it uses Microsoft Edge WebView2, which is already part
of Windows 10 and 11, so the .exe itself is only about 4 MB.

> Honest note: TrilogyWB is built and tested automatically (the browser logic, the ad blocker with the real
> filter lists, and a Windows build), but it has not been used much on real Windows PCs yet. If something
> looks wrong, please open an issue.

## Install

### Easiest: download TrilogyWB.exe

1. Open the **Releases** page of this repository and download `TrilogyWB.exe` from the latest version. If the latest release doesn't have it yet, open the **Actions** tab, pick the newest green **build** run and download the **TrilogyWB** file at the bottom (sign in to GitHub first).
2. Put it in any folder, for example `Documents\TrilogyWB`, and double-click it. Nothing to install.

The app has no digital signature yet, so Windows may show "Windows protected your PC". Click
**More info**, then **Run anyway**. If you'd rather not trust a downloaded .exe, build it yourself.

If Windows says WebView2 is missing (rare, mostly on old Windows 10), install the free
[WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) (Evergreen Bootstrapper) from Microsoft.

### Build it yourself

1. Install Rust from [rustup.rs](https://rustup.rs) (it also asks you to install the Visual Studio C++ Build Tools: say yes).
2. Download this repository (**Code → Download ZIP**) and unzip it.
3. Double-click `TrilogyWB\build.bat` and wait for `Built TrilogyWB.exe`.

That build runs on Windows 10 and 11. For Windows 7 and 8.1 there is a separate TrilogyWB-win7.exe (it needs
the WebView2 Runtime 109, the last one Microsoft made for them), built with `tools/build-win7.sh`
(MinGW and nightly Rust).

## Accounts and passwords

Your sign-ins (cookies) are kept in TrilogyWB's own folder, `%LOCALAPPDATA%\TrilogyWB\profile`, so they
survive restarts. Chrome's saved sign-ins and passwords can't be copied over, because Chrome locks them to
itself. Sign in once in TrilogyWB, and let it save the password when it offers.

## Memory Saver

On by default (Settings → Tabs and memory):

- A tab you haven't looked at for **30 seconds** is frozen: its scripts stop and it uses no processor time.
- After the time you pick (**2 minutes, 15 minutes, 1 hour, 4 hours or 10 hours**; 10 hours unless you
  change it) a background tab's page is closed to free its memory. The tab stays in the strip (its icon is
  faded) and loads again when you click it.
- With 2 minutes, only the **2** background tabs you looked at last keep their page. With a longer time, up
  to **10** do, and the one hidden longest closes first. A longer time means more memory in use when many
  tabs are open.
- Tabs playing music or video are never put to sleep.
- Hidden tabs are also told to use as little memory as possible, and tabs restored from last time only
  load when you open them.
- When the window is minimized, every page that isn't playing sound or loading is frozen at once and told
  to give back memory (the tab in view too, it wakes when the window comes back), the suggestions box is
  closed, and TrilogyWB's own memory is paged out.
- After **5 minutes** minimized, only the **2** background tabs you looked at last keep their page,
  whatever timer you picked; the others close and, when clicked, load again where you were (video time
  and scroll position). The timer still closes any background tab that reaches it.

Always on, whatever the setting:

- Pages and the frames inside them (ads, embedded videos) share one process instead of one each, and
  tabs on the same site share one process.
- Networking and audio run inside the main browser process instead of processes of their own.
- There is no back/forward cache, which would keep whole pages in memory; Back loads the page again from
  the disk cache.
- Graphics acceleration stays on for smooth scrolling and video.
- The ad blocker checks pages, frames, scripts, XHR/fetch, pings and sockets. Pictures, video, fonts and style
  sheets are not held up for it, so busy pages and video stay smooth; ad pictures are stopped with the frames
  and scripts that load them, and cosmetic filtering hides what is left.
- While you type a site's name or rest the pointer on a shortcut or bookmark, TrilogyWB already opens
  the connection to that site, so the page starts loading sooner.

Each page still needs its own memory, and heavy sites like YouTube or a Google search need the most.
Sharing processes is a little less safe than Chrome's site isolation, which keeps every site in its own
process.

## Blocked sites and proxy

Always on: the browser connects through a small relay inside TrilogyWB, on 127.0.0.1. The relay looks
site names up itself with Cloudflare (1.1.1.1) over HTTPS, so a provider that answers lookups with its own
warning page can't, and it sends the site name at the start of each connection in pieces (and plain
`http://` requests with their Host line split), so simple filters that read it don't match. Filters that put
the pieces back together, or block the site's address itself, are not beaten by this; a VPN is needed for
those. It needs no settings and Settings doesn't show it; only the proxy box is there.

The relay listens on four ports and a small proxy script gives each site one of them, because the browser
keeps at most 32 connections open to one proxy, which many tabs use up. Lookups are remembered in
`dns-cache.txt` in the data folder, so tabs restored at start don't wait for them; an answer that ran out
is used at once and refreshed in the background, and the sites of restored tabs and shortcuts are looked
up as TrilogyWB starts.

**Proxy**: an address from a VPN or proxy app, like `socks5://127.0.0.1:1080` or `http://127.0.0.1:8080`.
When set, pages go through it instead of the relay. TrilogyWB doesn't include a VPN service; a VPN app that
covers the whole computer needs nothing here. A change needs a restart.

## Default browser

Settings → Default browser tells Windows that TrilogyWB is a browser (for the current user only) and
opens the Windows page where you pick it; Windows 8 and later only let you choose the default yourself.
After that, links you open in other programs open as new tabs in the TrilogyWB window that is already
open. Links Windows meant for Edge (`microsoft-edge:`) open as the web address inside them where Windows
lets you hand them to another browser, and onion links open in a Tor window. If you move TrilogyWB.exe,
open it once from its new place and Windows is told again.

## Colours

Settings → Look picks the colour: Violet, Orange, Blue, Green, Pink or Grey. It tints the dark background
and panels with a shade of that colour, lights them with soft gradients and a gentle glow in it, and is the
accent for buttons and focus.
A Tor window always uses purple and a private window a grey blue.

## Private window

The Private button in the toolbar, Ctrl+Shift+N or Settings → Private window opens `TrilogyWB.exe --private`:

- A fresh profile in `tor-session\<process id>`, deleted when the window closes: no history, cookies,
  sign-ins, cache or downloads list are kept, and the window never sees the normal windows' sign-ins.
  The lookups it makes aren't added to `dns-cache.txt`.
- Edge's strict tracking prevention, the ad blocker, WebRTC limited to proxied connections, no link
  prefetching or pings, every permission request refused, and the same page script as a Tor window
  (no WebRTC, camera, microphone, location, Bluetooth or USB; time zone shown as UTC).
- It connects through TrilogyWB's relay like a normal window, so it is fast and gets past provider blocks,
  but sites and the internet provider still see the IP address, and sites can still recognise the browser
  in other ways. The Tor window hides the IP address.

## Clear browsing data

Settings → Clear browsing data, or Ctrl+Shift+Delete, as in Chrome: pick a time range (last hour, 24 hours,
7 days, 4 weeks or all time) and what to clear: browsing history (the History page, the sites the address bar
suggests and the downloads list), cookies and other site data, cached images and files, saved passwords and autofill data.

## Tor window

The Tor button in the toolbar (or Settings → Tor) opens a separate Tor window, `TrilogyWB.exe --tor`:

- The first time, TrilogyWB downloads the Tor Expert Bundle from dist.torproject.org, checks its SHA-256
  against the list published next to it, and keeps it in `tor\bundle` in the data folder.
- `tor.exe` runs hidden; the window's pages go only through its SOCKS port, with every site name resolved
  inside Tor (`MAP * ~NOTFOUND` for local lookups), QUIC off and WebRTC limited to proxied connections.
- Each Tor window gets a fresh, private profile in `tor-session\<process id>`, deleted when it closes (and
  at the next start if it was killed). No history, no saved passwords or form data, no extensions.
- Every page gets a script that removes WebRTC, camera, microphone, location, Bluetooth, USB and similar
  ways in, and reports the time zone as UTC; every permission request is refused; JavaScript runs without
  its JIT compiler.
- Bridges (obfs4, Snowflake, WebTunnel, meek) from the bundle, for where Tor itself is blocked.
- New identity: closes the window's pages and starts again with new circuits.

This is private, but it is not the Tor Browser: a Chromium-based window can still be told apart from other
users by fingerprinting (fonts, screen, graphics card), while the Tor Browser makes all its users look the
same. For strong anonymity use the official Tor Browser; the "Official Tor Browser" button opens it when it
is installed, or its download page.

## Search engines

Settings and the start page let you pick the search engine for words typed in the address bar: Google,
Bing, DuckDuckGo, Yahoo, Brave Search, Yandex, Ecosia, Startpage, or any quick search. Their keywords work in
the address bar too: `bing`, `ddg`, `yahoo`, `brave`, `yandex`, `ecosia`, `start` (like `ddg cats`).

While you type, suggestions show under the address bar, like Chrome's: sites from your history, bookmarks
and start page shortcuts (matched on your computer), and the suggestions of the search engine you picked
(`yt music` gets YouTube's). Move through them with the arrow keys and press Enter, or click one. To get the
search engine's suggestions, what you type is sent to it as you type, the same as in Chrome; turn this off
in Settings > Search ("Show search suggestions while typing"). A private or Tor window never asks. With a
SOCKS proxy set, only the sites are suggested.

## Google accounts and profiles

The round button next to ⋮ opens the Google accounts page: Sign in to Google, Switch Google account, Add
another Google account and Manage your Google account each open Google's own page, where the password is
typed; TrilogyWB never sees it. Below them is the list of profiles, with Switch to open one. Each profile has its own sign-ins, bookmarks,
settings, tabs and history, kept in `profiles\<name>` in the data folder (the first profile, Default, keeps
the top folder), and opens in its own window. The filter lists are shared. Google also lets one profile hold
several accounts (your picture on a Google page → Add another account).

## Safety warnings

Microsoft SmartScreen (warnings before scam and malware sites and downloads) is off by default and can be
turned on in Settings → Safety warnings (needs a restart). The warning page for a broken or fake security
certificate stays, with its Advanced option to open the site anyway.

## When something goes wrong

If TrilogyWB can't start, it says why in a message instead of closing silently, and `start.log` in
`%LOCALAPPDATA%\TrilogyWB` shows how far the start got.

Program errors, Windows exceptions and browser parts that stop are written to `crash.log` in the data
folder (`%LOCALAPPDATA%\TrilogyWB`). A page whose process stops is loaded again; if the whole browser part
stops, TrilogyWB opens again.

## Ad blocking

The lists are downloaded on first start and refreshed every 4 days (Settings → Update lists now). Until then
a small built-in list is used. The shield in the address bar shows how many ads and trackers were blocked
on the page. If a site breaks, click the shield to allow ads on that site only.

YouTube changes how it serves ads often, so YouTube ad skipping is a best effort: most ads are removed or
skipped, but now and then one may show for a moment.

## Keyboard shortcuts

| Keys | What they do |
| --- | --- |
| Ctrl+T / Ctrl+W | New tab / close tab |
| Ctrl+Shift+T | Reopen the last closed tab |
| Ctrl+Shift+N | Private window |
| Ctrl+Shift+Delete | Clear browsing data |
| Ctrl+Tab, Ctrl+Shift+Tab | Next / previous tab |
| Ctrl+1 … Ctrl+9 | Go to tab 1 … 8, or the last tab |
| Ctrl+L, Alt+D, F6 | Address bar |
| Ctrl+D | Bookmark this page |
| Ctrl+Shift+O | All bookmarks |
| Ctrl+J | Downloads |
| Ctrl+H | History |
| Alt+Home | Start page |
| F11 | Full screen |
| Ctrl+F, Ctrl+P, F5, Alt+←/→, Ctrl + mouse wheel | Find, print, reload, back/forward, zoom |

## History

Ctrl+H, or the clock button in the toolbar, opens the History page, like Chrome's: the pages you visited,
newest first and grouped by day, with the time and the site. Type in the search box to find a page by its
title or address (`music`), or click a site's name to see only that site. Delete a page with its ✕, or tick
several and press Delete; a site with no pages left is no longer suggested in the address bar. "Clear
browsing data" there clears by time range. Private and Tor windows keep no history.

## Pick up where you left off

Refresh a page, come back to a tab that was put to sleep, or open TrilogyWB again with its tabs, and a
video goes on from where it was, and the page goes back to where you had scrolled. It works on YouTube and
other sites, for videos over a minute; a video watched to the end starts over, and a link with its own start
time (`&t=`) is left alone. The places are kept in each site's own storage (the newest 60 per site, for 30
days), so "Cookies and other site data" in Clear browsing data clears them. Private and Tor windows don't
do this. Sign-ins stay as they are, but a site that starts a form or a checkout over on every load still
does so.

## Downloads

Downloads go to the folder Chrome uses: the one picked in Chrome's settings (read from Chrome's own
settings file, for the Chrome profile used last), or else the usual Downloads folder. A file with the same
name gets ` (1)`, ` (2)` and so on, like Chrome. The toolbar button appears after the first download and
fills a ring while files download; Ctrl+J or the button opens the Downloads page. The list is kept in
`downloads.json` (not in private or Tor windows). Nothing runs for downloads while nothing downloads.

**Download with** (Settings → Downloads):

- **Chrome**: the browser's own downloader (the default).
- **Fast**: TrilogyWB fetches the file itself over 8 connections at once (1 MB and up, when the site can
  send a file in parts), with the page's cookies, through the same secure DNS, relay or proxy as the pages.
  A connection that finishes early takes half of the biggest part still left. Pause, resume and cancel work
  as usual, and a file not finished when TrilogyWB closes waits paused and goes on where it stopped.
  The unfinished file is kept as `name.part` next to a small `name.part.json`. Other downloads, and every
  download in a private or Tor window, use the browser's own downloader.
- **IDM**: shown when Internet Download Manager is installed; downloads are handed to IDM, into the same
  folder and with the same name.

## Chrome extensions (experimental)

Settings → Chrome extensions can copy extensions from your Chrome. WebView2 supports only part of what
Chrome extensions do: extensions that change pages (for example Return YouTube Dislike or Dark Reader) may work,
but toolbar buttons and pop-ups don't show, so extensions you use through their pop-up won't.

## Where your data is

Everything is in `%LOCALAPPDATA%\TrilogyWB`: `profile` (sign-ins, cache, saved passwords), `settings.json`,
`bookmarks.json`, `session.json` (open tabs), `history.json` (the pages on the History page, at most
5000, and the sites the address bar suggests), `filters` (ad lists) and `extensions`. Delete the folder to start fresh.

## For developers

- `src/`: the browser logic (address bar, tabs, bookmarks, settings, ad blocker, messages), tested with
  `cargo test` on any system.
- `src/app/`: the Windows window and WebView2 parts.
- `ui/`: the tab strip, start page, settings and bookmarks pages, built into the .exe.
- `filters/builtin.txt`: the small list used before the full lists are downloaded.

The ad blocker is Brave's [adblock-rust](https://github.com/brave/adblock-rust); windows and web views come
from [tao](https://github.com/tauri-apps/tao) and [wry](https://github.com/tauri-apps/wry).

## License

MIT, see [LICENSE](LICENSE). The filter lists are downloaded from their makers and keep their own licenses.
