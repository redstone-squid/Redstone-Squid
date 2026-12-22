# Media processing deployment

Videos retain their original bytes, container, audio, timing, rotation, and metadata. The worker decodes a JPEG
thumbnail without transcoding the video. Audio is always preserved.
PNG, APNG, JPEG, GIF, and WebP images also retain their original bytes, including animation and metadata.
Other image formats are rejected.
Original videos can require a player that supports their source codec; processing does not guarantee browser playback.

Submission media processing is optional and disabled by default. The API streams an owned draft upload into private
object storage, and only the database worker claims the durable processing job. Enabling the feature keeps raw object keys private. The public build API serves processed image and video outputs
from approved submissions when `SQUID_MEDIA_PUBLIC_BASE_URL` points to the public API origin. It falls
back to `SQUID_SCHEMATIC_RENDER_PUBLIC_BASE_URL` when the media URL is unset.

## Worker image contract

The normal application image has no media toolchain. Local Compose and the production release workflow select the
`runtime-media` target, which installs both `/usr/bin/ffmpeg` and `/usr/bin/ffprobe`. Selecting that target only adds
the executables; it does **not** set `SQUID_MEDIA_ENABLED`.

The image pins all three inputs involved in installing FFmpeg:

- the Python/Debian base image by manifest digest;
- the Debian package universe to the `20260803T000000Z` snapshot; and
- `ffmpeg` to Debian version `7:7.1.5-0+deb13u1`.

The build verifies the installed Debian version and runs both executables. Updating FFmpeg security fixes is therefore
an explicit change to the base digest, snapshot date, and package version. The build still depends on the continued
availability of `snapshot.debian.org`; registry provenance and the published worker image digest are the durable
release artifacts.

The final container runs as unprivileged UID 10001. Compose drops all Linux capabilities and enables
`no-new-privileges` for the worker. FFmpeg input protocols are also restricted by the application to local files and
pipes.

## Enabling the feature

Production should configure the following exact names in the environment shared by the API and worker. This project
uses one underscore at the nested settings boundary, so `SQUID_MEDIA_ENABLED` is correct; `SQUID_MEDIA__ENABLED` is
rejected by strict configuration validation.

```dotenv
SQUID_MEDIA_ENABLED=true
SQUID_MEDIA_FFMPEG=/usr/bin/ffmpeg
SQUID_MEDIA_FFPROBE=/usr/bin/ffprobe
SQUID_MEDIA_WORKING_DIRECTORY=/var/lib/app/media-tmp
SQUID_WORKER_MEDIA_JOB_CONCURRENCY=1
SQUID_WORKER_MEDIA_CLEANUP_INTERVAL_SECONDS=60
```

The Compose worker supplies the three path settings, but keeping them explicit in a non-Compose deployment avoids a
PATH-dependent executable choice. Enabling must reach both processes: the API owns upload registration, while the
worker owns FFmpeg execution. No media-specific secret is required.

The worker retains the 60-second storage-cleanup loop even when `SQUID_MEDIA_ENABLED=false`, so disabling FFmpeg does
not strand raw objects or previously discarded processed artifacts. That dedicated loop is the sole cleanup owner;
processing batches never wait for object-store deletions during a storage incident.

Normalization workers heartbeat their queue claim while FFmpeg or object storage is busy. Publication leases are
renewed with that heartbeat and retain a 48-hour crash-recovery envelope, covering all three sequential video objects
under the maximum configured S3 retry and timeout bounds. Cleanup revokes an expired publisher before deleting its
partial objects, and periodically reconciles any committed artifact rows missing lifecycle metadata.

The first deployment containing migration `f4a5b6c7d8e9` is not a rolling worker upgrade: stop every older media
processing worker before applying the migration, then start only lease-aware workers. Older binaries do not publish
leases, so no database cleanup design can fence a put they resume after its bytes were deleted. Media is default-off
until the migration and new worker are both deployed; the 48-hour backfill grace protects rows committed before the
quiesced upgrade, but it is not a substitute for quiescing an old in-flight publisher.

Migration `d2e8f1a6b9c3` begins a separate rolling rename of the durable video-preview role. It expands the database and
new readers to accept both `poster` and `video_thumbnail`, but workers intentionally continue writing `poster` in this
deployment. The public API already presents either value as `video_thumbnail`. Switch durable writers only after every
older API and worker binary has drained; then backfill mutable rows and contract the check in later deployments.
Content-addressed schema-1 reports retain their historical `poster` field and are never rewritten for this rename.

With the local artifact backend, `/var/lib/app/objects` must be the same durable volume in the API and worker. With the
S3 backend, both processes instead need the same bucket, prefix, endpoint, and credentials through the existing
`SQUID_STORAGE_*` settings.

## Writable storage

The image creates three non-root-owned locations:

| Path | Purpose | Persistence |
| --- | --- | --- |
| `/var/lib/app/tmp` | API upload staging through `TMPDIR` | Ephemeral |
| `/var/lib/app/media-tmp` | Worker input, processed output, and poster staging | Ephemeral |
| `/var/lib/app/objects` | Raw and processed artifacts for the local backend | Durable shared volume |

Keep the two temporary directories private to one container. Do not share them between replicas. A terminated job can
leave files only until its process-local temporary directory is cleaned up; durable retry state and raw input remain in
object storage.

An image may be 20 MiB and a video 100 MiB. A draft may hold 200 MiB of sources and 220 MiB of outputs, which leaves
room for video thumbnails. A video job holds two copies of the source plus its thumbnail, so provision at least
512 MiB of scratch disk per concurrent job. The local artifact volume can retain roughly 420 MiB per draft across raw and processed objects, so size and monitor it independently.

## CPU and memory limits

The defaults below are subprocess backstops, not a substitute for a container or pod resource limit:

| Setting | Default | Scope |
| --- | ---: | --- |
| `SQUID_WORKER_MEDIA_JOB_CONCURRENCY` | 1 | Simultaneous processing jobs in one worker |
| `SQUID_WORKER_MEDIA_CLEANUP_INTERVAL_SECONDS` | 60 s | Always-on raw and processed object cleanup cadence |
| `SQUID_MEDIA_THREADS` | 2 | FFmpeg threads per child process |
| `SQUID_MEDIA_MEMORY_BYTES` | 2 GiB | Address-space limit per FFmpeg/ffprobe child |
| `SQUID_MEDIA_CPU_SECONDS` | 540 s | CPU-time limit per child |
| `SQUID_MEDIA_MAX_OPEN_FILES` | 128 | File descriptors per child |
| `SQUID_MEDIA_PROBE_TIMEOUT_SECONDS` | 15 s | Wall time for each probe |
| `SQUID_MEDIA_POSTER_TIMEOUT_SECONDS` | 120 s | Wall time for poster generation |
| `SQUID_MEDIA_JOB_MAX_ATTEMPTS` | 3 | Durable attempts before a job becomes dead |

At concurrency one, allow at least 3 GiB of container memory: the FFmpeg child can consume 2 GiB and the Python worker
may hold a verified output of up to 100 MiB while publishing it. A 4 GiB limit leaves more practical headroom. For each
additional concurrent job, budget another 3 GiB memory and 512 MiB scratch disk. Configure the host-level CPU, memory,
PID, and writable-layer limits in the deployment platform; the repository does not choose a one-size-fits-all machine
budget.

The submission contract rejects more than 10 images or 3 videos. Originals are copied without decoding or imposing
encoder constraints on duration, frame rate, or dimensions. Video thumbnail decoding is bounded by subprocess
memory and time limits.

## Verification

The focused static contract test is:

```console
uv run pytest tests/deployment/test_media_worker_image.py -m "not docker" --no-cov
```

To exercise the actual package snapshot and final user locally:

```console
docker build --target runtime-media --build-arg WITH_OBSERVABILITY=0 -t redstone-squid-media-worker .
docker run --rm --entrypoint sh redstone-squid-media-worker -ec \
  'test "$(id -u)" = 10001; test -w "$TMPDIR"; test -w /var/lib/app/media-tmp; ffmpeg -version; ffprobe -version'
```

With processing enabled and a public media base URL configured, the worker also copies image links
from new and existing builds. Every five seconds it selects one eligible link, newest builds first.
It accepts public IPv4 HTTP(S) destinations on ports 80 and 443 and up to 8 MiB per image.
After validation the worker stores the bytes in PostgreSQL with the source link. Include these
bytes in database capacity and backup estimates. Failed links keep their original URL and receive
up to three attempts, ten minutes apart. Removing the link also removes its copy.

It also asks Bilibili's API about each linked Bilibili video, with the same retries. The answer gives
the video's title, its cover, and the video behind a `b23.tv` short link. A rate limit pauses these
lookups for at least an hour.

The same worker backfills 80 × 80 and medium WebP previews for approved builds' linked images,
renders, video covers, and uploads. It uses the saved mirror when available, and a video's thumbnail rather than
the video. Public build previews include the preview URLs once they are ready; a build with only
videos is previewed by a video's still from then on. The endpoints check build and link visibility
and permit caching for five minutes.
