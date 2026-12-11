# Product concept: hiking carousel preparation

## Purpose

Create a local, review-first workflow that turns a folder from one hike into an
Instagram-ready carousel. The same post package also exports to TikTok photo
posts and should later support, for video packages, YouTube Shorts.

The first version accepts still images, short videos (MOV/MP4, 3–60 s), an
optional Komoot GPX export, and an optional `notes.md` with the author's facts and tips (parking, fees, difficulty).
Notes are user-supplied evidence. The GPX file is the preferred route source: it yields distance, elevation and a
rendered route slide. A route that ends within 100 m of its start height (a loop or
out-and-back) gets one "Höhenmeter" figure, any other ascent and descent. Walking time
is never stated: it depends too much on the walker. The default draft puts the route
slide second; a Komoot flyover video (file name contains "komoot") closes the carousel.
A Komoot screenshot is the fallback;
without either, the draft is a photo story with route facts marked unknown. The
system must never mutate the supplied source folder.

## A concrete result

For each run, the tool writes a self-contained post bundle below an output folder
inside the workspace, usually alongside the input path like
`artifacts/<hike>/output/` (ignored by Git):

```text
manifest.json              immutable input and tool versions
facts.json                 evidence-backed hike facts and open questions
post.json                  caption, slide plan, alt text, hashtags, review state
assets/source/             read-only source snapshot, named by content hash
assets/normalized/         canonical JPEGs; videos as 1080 × 1350 H.264/AAC MP4 + poster
assets/graded/             video slides and posters with the colour look, per strength
rendered/01.jpg … 10.mp4   final 1080 × 1350 carousel slides (MP4 for video slides)
review.html                local contact sheet and approval checklist
tiktok.json                optional TikTok selection (kept across --reset-output)
tiktok/                    photos and caption for manual upload
creative-brief.json        model input: evidence, notes, brand profile, previews
proposal.json              model output (kept across --reset-output)
caption.txt                final caption with hashtags (kept across --reset-output)
logs/events.jsonl          redacted structured operational events
```

The source snapshot is copied by default so a result remains reproducible even
when the original folder changes. A future explicit `--reference-source` option
may avoid copying, but it cannot claim reproducibility.

## Workflow

```text
local folder
    │
    ├─ 1. ingest and validate ──> content-addressed manifest
    ├─ 2. inspect ──────────────> EXIF/OCR/image quality/evidence
    ├─ 3. interpret (model) ────> schema-validated facts and slide proposal
    ├─ 4. plan and render ──────> deterministic carousel assets
    └─ 5. human review ─────────> approved post package
                                      │
                                      └─ optional official platform export
```

### 1. Ingest and validate

Code recursively enumerates allowed files, rejects symlinks that escape the
selected folder, computes SHA-256 hashes, records dimensions and timestamps, and
captures EXIF without modifying originals. It identifies likely route screenshots
using deterministic filename/type hints plus a model classification result.

The manifest records hashes, not just filenames. Rerunning the same version of a
stage on the same manifest must reuse its result. A changed source file creates a
new post run; it must not silently overwrite a reviewed package.

### 2. Extract evidence

Deterministic extractors provide EXIF location/time, image dimensions, orientation,
OCR text, and visual-quality measurements. A vision model receives bounded-size
derivatives and returns only structured observations: landscape, route markers,
recognizable landmarks, candidate lead photos, and text read from the route image.

Every fact has these fields:

```json
{
  "value": "12.4 km",
  "source": "komoot-screenshot.png",
  "source_kind": "ocr",
  "confidence": "high",
  "review_required": false
}
```

"How to get there", parking, permits, trail closures, and safety claims are not
inferable from a typical image set. In the POC they remain `unknown` unless the
route screenshot or user-supplied metadata supports them. The review page makes
open questions prominent. A later, separately approved enrichment step may use
authoritative map/operator data and must attach a URL and retrieval date to every
claim; it must never be implicit web browsing by the model.

### 3. Generate a post proposal

The creative call consumes only the evidence ledger and approved brand profile,
not free-form project history. It returns JSON conforming to a versioned schema:

- a short, factual hike summary;
- several caption alternatives with a chosen one;
- a carousel storyboard of 2–10 slides;
- per-slide source asset IDs and optional overlay copy;
- image alt text and limited, configurable hashtags;
- unsupported-claim flags and questions for the reviewer.

The model may suggest a humorous hook, but cannot change factual values, invent
directions, or select an asset absent from the manifest. The caller validates the
schema, source IDs, text limits, and factual claim references before render.

### 4. Compose and render

The composition engine is conventional code. It uses a named, versioned template,
fixed typography, a safe text area, deterministic crop/pad rules, and a fixed
seed for any layout variation. It creates a portrait 4:5 master at 1080 × 1350;
the template may use a smaller overlay-safe region without hiding essential photo
content. It also strips EXIF from public output by default while retaining the
private evidence record.

The route slide is drawn from the GPX snapshot: the track on a topographic base
map, start/end markers, a stats row, and an elevation profile. The base map is
rendered locally from OpenFreeMap vector tiles (land cover, water, roads, paths,
places, peaks, huts) and Mapzen Terrain Tiles (light hillshade, contours); labels
avoid the route, and huts and peaks on it take precedence. Tiles are cached in
`~/Library/Caches/hikepost/tiles`; tile requests reveal only the map area, never
post data. The slide carries the required map attribution.

A normal first carousel is: hook/cover; route facts; access or `verify before
you go`; selected photos; practical notes; and a modest call to action. It need
not fill ten slides when fewer make a better story.

### 5. Review is a state machine

`draft → rendered → reviewed → approved → exported` is persisted in `post.json`.
Only `approved` packages can reach a platform command. `--confirm` is required
for a network write. Publishing is never a side effect of rendering or analytics.

The reviewer checks route facts, rights/people in photos, local restrictions,
overlay readability, caption, disclosure, and platform-specific crop. Revisions
are new immutable versions, with an explicit parent post ID.

## Scope boundaries

The POC edits video only to fit a carousel slide: crop (route videos: fit on a
blurred backdrop), drop a trailing black outro, cap at 60 s, encode H.264/AAC; no
overlays on video slides. Photos and videos share one deterministic colour look
(a 3D LUT: gentle contrast, highlight roll-off, vibrance for blue, turquoise,
green and gold) with a strength per slide; there is no per-image retouching.

It does not search the web, autonomously publish, fabricate access advice, or
optimize content from performance data. Reel/Short rendering and performance
recommendations follow only after the post package is stable.
