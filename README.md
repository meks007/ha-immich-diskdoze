<div align="center">

<img src="custom_components/immich_diskdoze/brand/icon.png" width="112" alt="Immich DiskDoze icon">

# Immich DiskDoze

### Let your photos move. Let your disks rest.

A cache-first Immich slideshow for Home Assistant.<br>
Preload your photos once, then play them locally—without fetching every slide from your server.

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=meks007&repository=ha-immich-diskdoze&category=integration)

![Home Assistant](https://img.shields.io/badge/Home%20Assistant-Custom%20integration-18BCF2?logo=homeassistant&logoColor=white)
![Immich](https://img.shields.io/badge/Immich-3.2%2B-4250AF)
![Cache](https://img.shields.io/badge/Slideshow-Local%20cache-12937D)

</div>

## Why DiskDoze?

A photo frame shouldn't need to wake up your storage for every picture. DiskDoze downloads the images in an Immich album or your favorites to Home Assistant, then rotates through the cached copies locally. A background sync picks up changes separately from the slideshow.

| | |
|---|---|
| 💾 **Persistent cache** | Keep downloaded images across restarts and reloads. |
| ⚡ **Background preload** | Start Home Assistant without waiting for the whole album to download. |
| 🌙 **Quieter playback** | Rotate cached photos without contacting Immich for each slide. |
| 🖼️ **Flexible display** | Random or sequential order; fit, crop, or pair portrait photos. |
| 🛟 **Offline playback** | Continue displaying indexed cached photos when Immich is unavailable. |
| 🏠 **Native entity** | Use an image entity with regular Home Assistant picture cards. |

> [!IMPORTANT]
> DiskDoze reduces requests caused by the slideshow; it cannot guarantee that disks spin down. Synchronization, Immich's database, other clients, and storage configuration can still access them.

## Installation

### HACS / Home Assistant Marketplace

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=meks007&repository=ha-immich-diskdoze&category=integration)

1. Click the button and confirm adding the custom repository if prompted.
2. Download **Immich DiskDoze**, then restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and search for **Immich DiskDoze**.
4. Enter your Immich URL and API key, then select an album or **Favorites**.

**Manual alternative:** add `https://github.com/meks007/ha-immich-diskdoze` as an **Integration** under HACS → Custom repositories, then download it. Or copy `custom_components/immich_diskdoze` into your Home Assistant `custom_components` directory and restart.

### Requirements

- Home Assistant with config-entry background tasks and runtime data. Tested on Home Assistant 2026.12 with Immich 3.4.2: setup, sync, preview and full-size images, restart, and reauthentication.
- Immich **3.2 or newer**.
- An Immich API key with **`album.read`**, **`asset.read`**, **`asset.view`**, and **`asset.download`**. Album access is needed for the setup picker, even when choosing Favorites. The `asset.download` permission is required for full-size images when Immich redirects to the original asset.
- Enough free space on Home Assistant storage for the selected collection.

## Make it yours

Open **Configure** on the integration to adjust:

| Setting | Default | What it does |
|---|---:|---|
| Image interval | 60 seconds | Time between slides. |
| Sync interval | 24 hours | How often to check Immich for changes. Set to `0` for startup-only sync. |
| Selection order | Random | Shuffle the cached pool or use Immich's returned order. |
| Layout | Combine portraits | Pair two portrait photos, crop to fill, or fit without cropping. |
| Rendition | Preview | Cache Immich previews or full-size renditions. |

**Sync can wake your server's disks.** It also runs once when the integration starts or reloads. Scheduled syncs retry after up to 30 minutes on failure. Set the interval to `0` to avoid periodic sync; reload the integration to sync again.

### Add a picture card

Replace the entity ID with the one created in your Home Assistant installation:

```yaml
type: picture-entity
entity: image.your_diskdoze_slideshow
show_name: false
show_state: false
fit_mode: contain
```

## How the cache works

1. **Restore:** existing cached images are loaded in the background when the integration starts.
2. **Sync:** the selected collection is checked against Immich. Missing or changed images are downloaded, with up to three downloads at a time.
3. **Play:** slides are rendered from Home Assistant's local cache; rotation itself makes no Immich requests.

The cache lives under `/config/.storage/immich_diskdoze/<entry-id>/<preview-or-fullsize>/`. Each entry and rendition is isolated. Switching renditions retains the old cache. Removing an integration entry deletes its cached photos for both renditions. Removed images and old rendition caches remain until the entry is removed; delete obsolete files manually if needed. There is **no automatic cache-size limit**. Cached photos are subject to your Home Assistant storage and backup privacy settings.

The image entity exposes `cached_images`, `total_images`, `sync_status`, `last_sync`, and `asset_ids` attributes. `last_sync` resets on reload. If a download fails, the previous cached file is kept. Full-size requests can download original assets when Immich redirects to them, including their metadata. Images larger than 30 MiB are rejected. The integration does not play videos.

## Troubleshooting

- **No pictures yet:** first sync is still in progress, the album is empty, or the API key is missing a required permission. Check the entity's `sync_status` and Home Assistant logs.
- **Full-size images fail:** check for HTTP 302/403 errors, grant `asset.download`, and check the 30 MiB per-image limit. Full-size uses a separate cache and can take longer to preload.
- **Immich is offline:** previously indexed cached pictures should keep rotating; a new cache needs an initial successful sync.
- **Disk space is growing:** removed images and unused renditions remain cached until the integration entry is removed. Inspect the cache path above before deleting unused data.
- **An image is not updated:** sync checks Immich's thumbnail hash, falling back to its update timestamp. Check Immich and the logs if the generated rendition or metadata has not changed.

## Development

Local tests use stubs and simulated HTTP responses; they do not replace testing against a real Home Assistant and Immich installation:

```bash
python3 -m unittest discover -s tests -v
```

Issues and contributions are welcome in this repository. This project is independent and is not affiliated with Immich, Home Assistant, or HACS.
