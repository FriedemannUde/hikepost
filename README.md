# hikepost

Turns a hike's photos, videos and GPX track into a social media carousel. AI writes
the draft, code validates and renders it, and a human approves it before anything
goes online.

![Four slides of a carousel: lake photo, route map with elevation profile, photo with caption overlay, lake photo](docs/assets/carousel.jpg)

Four of nine slides from a [published post](https://www.instagram.com/p/DgzX1yAlUol/).

## How it works

1. Put photos, short videos, a Komoot GPX export and notes into
   `artifacts/<hike>/input/`.
2. A coding agent looks at the media and proposes caption, slides and alt text as
   structured data. Its instructions allow only facts from the notes, GPX or EXIF
   data, and it lists what you should check.
3. `hikepost` validates the proposal, flags figures without evidence and renders the
   carousel, including a route map with elevation profile drawn from the GPX track.
4. You check the facts and approve; nothing is posted unreviewed. Publishing to
   Instagram needs an approved post and `--confirm`; TikTok gets a folder to upload
   by hand. Reels go to TikTok and YouTube with a command of their own.

The [concept](docs/concept.md) says what it does and why, the
[architecture](docs/architecture.md) how it is built, and
[platforms](docs/platforms.md) how the social networks are connected.

## Usage

```text
uv sync
uv run hikepost hike new "Höllental"
uv run hikepost hike notes "Höllental" < notes.txt
uv run hikepost hike list
uv run hikepost post create "Höllental" [--reset-output]
uv run hikepost post creative-brief "Höllental"     # input for the agent
uv run hikepost post apply "Höllental"              # validate and render its proposal
uv run hikepost post review "Höllental"
uv run hikepost post approve "Höllental"
uv run hikepost auth b2                             # once, in your own terminal
uv run hikepost auth instagram                      # once, in your own terminal
uv run hikepost auth instagram-insights             # once, in your own terminal
uv run hikepost auth tiktok                         # once, in your own terminal
uv run hikepost auth youtube                        # once, in your own terminal
uv run hikepost auth status
uv run hikepost media test --confirm
uv run hikepost instagram publish "Höllental" [--confirm]
uv run hikepost instagram insights                  # all posts into artifacts/
uv run hikepost instagram inspiration [--days 7]       # other accounts' outlier reels
uv run hikepost instagram watch @account [--reels 3]   # its strongest reels as review folders
uv run hikepost tiktok export "Höllental"
uv run hikepost tiktok upload reel.mp4 [--at "2027-01-31 18:00" | --now] [--cover-at 19] [--confirm] < caption.txt
uv run hikepost tiktok update [--at "2027-01-31 18:00" | --now] [--cover-at 19] [--confirm] < caption.txt
uv run hikepost tiktok insights                     # recent posts into artifacts/
uv run hikepost youtube upload reel.mp4 --title "Titel" [--thumbnail cover.jpg] [--confirm] < description.txt
uv run hikepost youtube thumbnail VIDEO_ID cover.jpg [--confirm]
uv run hikepost youtube insights                    # all videos into artifacts/
uv run hikepost reel media "Höllental" "3 IMG_1234.MOV"  # graded clips for Edits
uv run hikepost reel beats ~/Movies/export.mp4         # frames to cut on
uv run hikepost reel check ~/Movies/export.mp4         # folder for the reviewing agent
uv run hikepost reel watch "<link>"                    # any public reel or TikTok video as such a folder
uv run hikepost reel list                              # finished reels by state, with missing files
uv run hikepost reel mark 43b posted                   # move a reel to open, posted or shelved
```

In Claude Code, ask for a new post in plain language; it follows
[the post workflow](docs/post-workflow.md); reels are cut in Edits along
[the reel workflow](docs/reel-workflow.md).

## Data and license

Route maps are drawn locally from free, keyless sources:
[OpenFreeMap](https://openfreemap.org/) vector tiles (© OpenStreetMap
contributors, ODbL; © OpenMapTiles schema) and
[Mapzen Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) on AWS Open
Data for hillshade and contour lines (sources such as SRTM and EU-DEM; see its
[attribution](https://github.com/tilezen/joerd/blob/master/docs/attribution.md)).
The attribution is drawn on each map slide.

Code: [MIT](LICENSE). The photos are not covered: © Friedemann Ude, all rights
reserved.
