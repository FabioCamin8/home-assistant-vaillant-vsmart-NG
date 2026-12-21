# MiGo iOS: extracting the app bundle and data for analysis

The Android APK is the primary source for this fork. The iOS app is useful
for finding features or API calls that the Android app does not expose. This
page explains how to obtain evidence from a non-jailbroken iPhone.

## Official iOS metadata

- App Store: <https://apps.apple.com/it/app/migo-your-heating-assistant/id1023682652>
- Bundle ID: `com.vaillantgroup.migo.thermostat`
- Current App Store version at the time of writing: `2.4.2`
- Minimum iOS: `15.0`
- Seller: Vaillant GmbH
- The Android app we decompiled is `2.4.5.0`, so the iOS app is a little
  older. Some Android features may not exist on iOS yet.

There is no public official IPA download. Do not use IPA mirror or
"modded/decrypted IPA" sites: they are untrusted and may violate the app's
licence. Use only an app you purchased with your own Apple ID.

## Option A: WQ Files on the iPhone (recommended when available)

WQ Files ("Worse Query Files") is a third-party sandbox-escape file browser
for iOS 26/27. Use it only on your own device. Project:
<https://github.com/kolbicz/wqfiles>

1. Open WQ Files and open the **App Data** (or **Apps**) list.
2. Find MiGo by name or by bundle ID
   `com.vaillantgroup.migo.thermostat`.
3. Create a ZIP of the app data container. In WQ Files you can long-press the
   folder and use **Compress**, or use **Back Up App Data** where available.
4. If the container is large, include at least:
   - `Library/Preferences/`
   - `Library/WebKit/`
   - `Library/HTTPStorages/`
   - `Library/Cookies/`
   - `Library/Application Support/`
   - `Documents/`
   Avoid `tmp/` and large image caches when possible.
5. To obtain the installed app bundle, look for **Applications**,
   **App Bundles** or search for `MiGo.app`. If the `.app` bundle is listed,
   copy/zip it as well. It is fine to send it as `MiGo.app.zip`; wrapping it
   in a `Payload/` directory and renaming to `.ipa` is optional.
6. Move the ZIP to **On My iPhone** / Files and share it.

The app data container normally contains:

- `Library/Preferences/com.vaillantgroup.migo.thermostat.plist`
- `Library/WebKit/com.vaillantgroup.migo.thermostat/WebsiteData/`
  (LocalStorage, IndexedDB, cookies, cache for the settings WebView)
- `Library/HTTPStorages/` (cached API responses)
- `Library/Caches/`
- `Documents/` and `Library/Application Support/`

The WebKit and HTTP storage folders are often more useful than the IPA: they
can contain the settings WebView's API responses, local storage keys and
cached endpoints.

If WQ Files does not show the `.app` bundle, use one of the IPA methods
below. The app data container is still useful without the bundle.

## Option B: App Store IPA (only your own purchase)

The IPA is a `.app` bundle inside a ZIP with a `Payload/` directory. The
App Store version is FairPlay-encrypted; without jailbreak you cannot read
the native executable, but `Info.plist`, localization files, resources and
embedded web assets may still be readable.

Ways to download your purchased copy:

- **Apple Configurator 2** on macOS: sign in with the purchasing Apple ID,
  download/add the app to a device, then look for the cached `.ipa` under
  `~/Library/Group Containers/K36BKF7T3D.group.com.apple.configurator/`.
- **iMazing** on macOS/Windows: use the app-management/library feature to
  download and export the app you purchased.
- **ipatool** (cross-platform CLI): authenticate with your Apple ID (2FA),
  download by bundle ID `com.vaillantgroup.migo.thermostat`, and keep the
  IPA local.

The exact UI and cache paths change between tool versions. Search the tool's
cache directory for `*.ipa` after the download.

## Option C: network capture without the IPA

If the iOS app uses the same server APIs, a capture is often more useful than
the binary.

- **Safari Web Inspector**: connect the iPhone to a Mac, enable Web Inspector
  on the iPhone, open the MiGo settings WebView, and check Safari's Develop
  menu. A WKWebView is inspectable only if the app opts in; if it appears,
  inspect its network requests.
- **Proxy capture**: configure the iPhone Wi-Fi proxy to a local
  mitmproxy/Charles instance, install and trust the proxy CA profile, then
  navigate through the settings, schedule, room and user screens. Some apps
  use certificate pinning; if the connection fails, proceed with the app
  data or IPA option instead.
- Export a HAR and remove `Authorization`, `Cookie` and any access/refresh
  token before sharing. The API host is generally `app.netatmo.net`.

The most useful capture points are the screens that still have app-only
features: schedule creation/editing/deletion, room assignment/rename, user
sharing, pairing/installer flows and notifications.

## What to send

Most useful first:

1. `MiGo.app` bundle ZIP or IPA (app resources; no account data).
2. App data container ZIP, especially `Library/Preferences`,
   `Library/WebKit`, `Library/HTTPStorages` and `Library/Cookies`.
3. Screenshots of the iOS app screens that show features not present in the
   Android app (programmi, stanze, utenti, pairing, notifiche).
4. Optional: sanitized HAR from the network capture.

## Privacy and limitations

- The app data container may contain OAuth access/refresh tokens, cookies,
  email/account identifiers, home/device IDs, schedules and location data.
  **Do not publish it or upload it to a public service.** Review it first.
  If needed, we can redact it locally before sharing.
- The App Store executable is FairPlay-encrypted. With a non-jailbroken
  iPhone the Swift/Objective-C native code cannot be decrypted reliably. We
  can still inspect `Info.plist`, localized strings, bundled resources,
  embedded web assets, cached API data and app preferences.
- The Android APK and iOS app are different builds. The Android app is
  `2.4.5.0`; the iOS App Store version is `2.4.2`. Some APIs or UI features
  may exist only in one of them.

## What we will do with the data

- Compare the iOS localization strings and resources with the Android
  decompilation.
- Extract API hosts, paths, WebView URLs and feature flags from preferences,
  HTTP storage and WebKit storage.
- Identify endpoints for schedule editing, room management, sharing,
  notifications or other app-only features.
- Add verified native entities/controls to the fork where the API payload
  can be determined.

The first inspected WQ Files app-data backup is summarised in
[MIGO_IOS_CACHE_ANALYSIS.md](MIGO_IOS_CACHE_ANALYSIS.md).
