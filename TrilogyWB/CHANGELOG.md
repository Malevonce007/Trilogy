# Changelog

## 1.0.12
- Settings → Downloads → **Download with**: Chrome (as before), **Fast** or **IDM**.
  Fast fetches a file over 8 connections at once, splits the remaining part again when a connection
  finishes early, and goes on where it stopped after a pause, a lost connection or a restart of TrilogyWB.
  It uses the page's cookies and the same secure DNS, relay or proxy as the pages. Small files, sites that
  can't send a file in parts, private and Tor windows still use the browser's own downloader.
  IDM (shown only when Internet Download Manager is installed) hands the download to IDM, into the same folder

## 1.0.11
- Less memory in the background: when the window is minimized, every page that isn't playing sound is
  frozen at once (the tab in view too), the suggestions box is closed, and TrilogyWB's own memory is paged
  out. After 5 minutes minimized, only the 2 background tabs looked at last keep their page; the others
  close and pick up where they were when clicked. The tab timer in Settings still applies on top of this

## 1.0.10
- History page, like Chrome's (Ctrl+H, or the clock button in the toolbar): the pages you visited, newest
  first and grouped by day, with their time and site. Search it, show more from one site, delete pages one
  by one or tick several, or open Clear browsing data. Private and Tor windows keep no history
- Pick up where you left off: after a refresh, a sleeping tab waking up or a restart, a video goes on from
  where it was (YouTube and other sites, videos over a minute) and the page goes back to where you had
  scrolled. A link with its own start time (`&t=`) is left alone; a video watched to the end starts over.
  YouTube moving to another video in the same tab now also updates the tabs kept for next time

## 1.0.9
- Suggestions under the address bar while typing, like Chrome's: sites from your history, bookmarks and
  start page shortcuts, and the search engine's own suggestions (`yt music` gets YouTube's). Use the arrow
  keys and Enter, or click one. The search engine's suggestions can be turned off in Settings > Search and
  are never asked for in a private or Tor window

## 1.0.8
- Memory Saver: pick how long a background tab keeps its page before it closes, from 2 minutes to 10 hours
  (10 hours by default). With a longer time up to 10 background tabs stay loaded instead of 2. Tabs still
  freeze after 30 seconds

## 1.0.7
- Downloads, like Chrome's: a downloads button in the toolbar (shown once something is downloaded, with a
  ring that fills while files download) and a Downloads page (Ctrl+J) to open a file, show it in its folder,
  pause, resume, cancel, retry or take it off the list. Files go to the folder Chrome downloads to (the
  folder picked in Chrome, or the usual Downloads folder). A private or Tor window forgets its list on close
- Google accounts page (the round profile button): sign in, switch, add or manage a Google account on
  Google's own pages, and switch between profiles in one click
- Settings: the network part only shows the proxy box now; the always-on secure lookups and unblocking
  work the same, without the explanation and test button

## 1.0.6
- Default browser: Settings shows whether Windows saved TrilogyWB's registration and, if not, which
  registry key it refused and why; the result is also written to start.log and crash.log

## 1.0.5
- Plainer look: dark surfaces tinted with one colour (Violet, Orange, Blue, Green, Pink or Grey, in Settings),
  with soft gradients and a gentle glow in that colour; simpler tabs, address bar, start page and settings
- Shortcuts sit centred on the start page, with Add shortcut centred on its own row below them
- Default browser: Settings has a button that registers TrilogyWB with Windows (for the current user,
  no administrator rights) and opens the Windows page to pick it. Links from other programs open as new
  tabs in the window that is already open; links Windows sends to Edge (microsoft-edge:) open as the web
  address they carry; onion links, from anywhere, open in a Tor window
- Clear browsing data, like Chrome's: a time range (last hour to all time) and history, cookies and site
  data, cached files, saved passwords or autofill data; Ctrl+Shift+Delete
- Private window (Ctrl+Shift+N or the Private button): a fresh profile wiped on close, Edge's strict
  tracking prevention, WebRTC limited, every permission request refused and some details sites use to
  recognise a computer evened out; it connects like a normal window, so it stays fast, but sites and the
  internet provider still see the IP address
- Tor windows search with DuckDuckGo, since Google and Bing often refuse searches through Tor
- The Windows 7 build keeps its icon again

## 1.0.4
- New look of its own: colourful themes (Aurora, Sunset, Ocean, Forest, Candy, Midnight), pill tabs, a glowing
  address bar, a colourful start page and settings
- Tor window: downloads and checks the official Tor, wipes everything on close, blocks WebRTC, location and
  other leaks, bridges for where Tor is blocked, new identity, and a button for the official Tor Browser
- Faster with many tabs: the ad blocker no longer holds up pictures, video, fonts and style sheets; the relay
  uses four ports so connections don't queue; lookups are remembered across restarts and refreshed in the
  background
- Less memory: background tabs freeze after 30 seconds; only the 2 last-used background tabs keep their page,
  the others close it (and any tab unused for 2 minutes); networking and
  audio run in the main process; no back/forward cache
- Settings no longer name the browser engine or the lookup service

## 1.0.3
- A start that fails shows a message and writes start.log, instead of closing silently
- Windows 7 and 8.1 get their own TrilogyWB-win7.exe; TrilogyWB.exe is the normal Windows 10 and 11 build
- Always gets past internet provider blocks: TrilogyWB's own relay looks sites up with Cloudflare (1.1.1.1)
  over HTTPS and sends site names in pieces; a test button in Settings
- Proxy setting for VPN and proxy apps (HTTP, HTTPS, SOCKS4, SOCKS5)
- Search engines: Bing, DuckDuckGo, Yahoo, Brave Search, Yandex, Ecosia and Startpage besides Google, with
  a picker on the start page
- Bookmark import from Firefox, Opera, Opera GX, Brave, Vivaldi, Yandex and Chromium, besides Chrome and Edge
- Profiles: separate sign-ins, bookmarks and settings per profile, for more than one Google account
- Microsoft SmartScreen warnings can be switched on in Settings (off by default)
- crash.log in the data folder; a page whose process stops is reloaded, and a program error while
  handling one event no longer closes the browser
- No limit on the number of page processes

## 1.0.2
- Secure DNS (DNS over HTTPS) in Settings: Cloudflare, Google, Quad9, AdGuard or your own address

## 1.0.1
- Fixed: the × button on shortcut tiles didn't remove them
- Uses less memory: pages share processes with their frames, at most 4 page processes; pages give back
  memory when the window is minimized
- Faster: connects to a site early while you type its name or point at a shortcut or bookmark
- TrilogyWB.exe is a single file (MinGW builds carry WebView2Loader.dll inside)

## 1.0.0
- First version
- Chrome-like window: tabs, address bar with back/forward/reload, bookmarks bar, Chrome's dark colours
- Address bar searches when you type words; keywords like `yt`, `w`, `maps` search that site
- Start page with one-press search buttons and shortcut tiles you can add, remove and reorder
- Ad and tracker blocking with EasyList, EasyPrivacy, uBlock filters, ABPindo and Peter Lowe's list,
  refreshed every 4 days; hides ad boxes; removes and skips YouTube ads; allow ads per site
- Memory Saver: background tabs freeze after 2 minutes and close after 20 (not while playing sound);
  restored tabs load only when opened; Edge background services turned off
- Stays signed in; offers to save passwords
- Bookmarks: import from Chrome and Edge, or from an exported bookmarks file
- Reopens your tabs from last time; Chrome's keyboard shortcuts; video full screen
- Experimental: copy Chrome extensions
