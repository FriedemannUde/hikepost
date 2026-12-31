# Reel workflow

How an agent builds a reel from a hike's media in Edits, Instagram's video editor for
macOS. `hikepost` prepares the media; the agent drives Edits through the MCP server
that Edits itself provides. `hikepost` has no Edits integration of its own.

## 1. Grade the media

```text
hikepost reel media "<title>" "<file>" ["<file>" …] [--look-strength 1.0]
```

Files are named as in `artifacts/<title>/input/`. Each is written with the colour look
of the carousel slides to `~/Movies/hikepost/<title>/<name>-look100.jpg` or `.mp4`
(the number is the strength): upright, full resolution, without metadata. Videos are
H.264 at a high quality and therefore large. A file that exists is reused. The look is
an SDR LUT: for an HDR video (HLG or PQ) the command warns, and `post create` adds a
review question, because its colours come out wrong.

The folder lies outside the repository because Edits runs sandboxed and reads only
below `~/Movies`. Use only these graded files in Edits and apply no further look,
filter or LUT there: grading twice overdoes it, and photos and videos would no longer
match the carousel.

## 2. Build the reel in Edits

Times are seconds on the timeline, positions normalized canvas coordinates
(`getCapabilities` lists the conventions).

| Step | Tools | Behaviour to know |
|---|---|---|
| Project | `newProject`, `setAspectRatio` `9:16`, `setTitle`, `setCanvas` | The 9:16 canvas is 1440×2560; the export sets the output resolution. A new project runs at 60 fps. Set 30 fps with `setCanvas` before the first cut: it is the source rate and the safe rate for Instagram, and a later change rounds every cut between two 30 fps frames up by half a frame. |
| Clips | `addMedia` | Inserts at the cut nearest the playhead, not at the end. Before each append, `seek` past the end (it clamps). `reorderClip` fixes the order. |
| Source range | `trim` (`left`, `right`), `slipClip` | `addMedia` adds the whole video and photos for 3 s; trim the left edge by the source in-point, the right edge to the length. |
| Framing | `setTransform` `fitMode: fill` | Photos come in fitted with black bars; `fill` crops to the canvas. |
| Pan a photo | `setTransformKeyframes`, `getTransformKeyframes` | Times are clip-relative and must lie strictly inside the clip; keyframes are linear. A photo filled into 9:16 at scale 1.33 leaves 0.17 of the canvas width on each side, so its centre `x` stays within 0.33–0.67. |
| Text | `addText`, `setTextFont`, `setTextStyle`, `setTextPosition` | `setEmphasis` `backgroundPill` with a `color` gives the text box behind each line. An emoji at the end of a line that fills the width wraps alone onto a new line: shorten the text or drop the emoji. Instagram and TikTok draw their own controls over the reel: keep the text box's top edge (`y − boxHeight / 2` from `getElement`) at `y` 0.14 or below, its bottom edge above 0.75, and the strip right of `x` 0.87 free below `y` 0.55. Tall phones also crop the sides: keep the whole box, padding and emoji included, within `x` 0.06–0.94. Edits reports only the wrapping width (`boxWidth`), so measure the box in a `frameSheet`; break a line that is too long. A text grows from its centre, so a longer text moves its top edge up: check the edges after every text change. |
| Layers | `moveToLayer`, `tracks` | A higher track index draws on top. A moved element displaces overlapping ones to a new top track; empty tracks disappear, which shifts the indices. |
| Audio | `setFade`, `applyEdits` `setVolume` | Video clips keep their own sound under the music; set their volume to 0 for music only. `setFade` sets omitted sides to 0. |
| Swap media | `replaceElementMedia` | Keeps position, length, keyframes and volume but resets the source in-point to 0: `slipClip` it back. |
| Music | `elements`, `addMusicTrack`, `searchMusic`, `getMusicTrackDetails` | Check `elements` for music first: the person often picks the song in the app. In a project with music, `addMusicTrack` adds at the playhead; a licensed song may come as a short window (`warning: duration`). |
| Cut to the beat | `setBeatDensity`, `beatMarkers`, `applyEdits`, `elements` | Cut on the beats of [step 3](#3-find-the-beats), each on the last frame at or before the beat. Trims take relative deltas, so compute each from the boundary `elements` reports and check every boundary afterwards: shortening a main clip can shorten an overlay above it, even replace it under a new id, and leave a photo's pan ending early or its last keyframe past its end. `applyEdits` runs many trims as one undo step. |
| Check | `frameSheet` with `times` | Renders the composition at the given times, text included. |
| Save, export | `saveProject`, `setExportSettings`, `export`, `exportStatus` | The first `setExportSettings` call needs resolution, ratio, quality, dynamic range and frame rate together. Their `frameRate` sets only the bitrate. They apply to `export` only, not to the export panel in the app, which keeps its own values (even HDR): check it before exporting by hand. `export` writes HEVC, only to a new file below `~/Movies`. |

The person often edits the project in the app between turns, which changes element
ids and times. Read `elements` again before every change and keep their edits.

Tools are loaded on demand; search the tool list by the behaviour you need (for
example "emphasis" or "background"), not only by the visible result.

## 3. Find the beats

A cut sits on the last frame that starts at or before its beat, `floor(t × fps) / fps`.
A picture that changes after the sound is noticed sooner than one that changes before
it (ITU-R BT.1359: about 45 ms against 125 ms), so rounding to the nearest frame can
already be heard.

A text or card starts on the cut or on a beat of its own. A few frames after a cut it
looks like a slip.

Edits' `beatMarkers` gives beats and downbeats in timeline seconds. They are often
wrong, so ask the person whether they sit on the music; hand-placed markers
(`addBeatMarker`) take precedence. Edits cannot analyse licensed music itself
(`audioOnsets`, `audioLevels` fail), so where its markers are wrong, measure the
music from an export:

1. Mute the video clips, export at 720p and 30 fps to a new file below `~/Movies`.
2. Run:

   ```text
   hikepost reel beats "<export.mp4>" [--fps 30] [--beats-per-bar 4] [--json]
   ```

   It lists each beat's time, whether a bar starts there, and the frame to cut on.
   It does not mark accents such as a bass hit or a drop; for a cut on one, ask the
   person where it falls.
   Times are timeline seconds, since the export starts at the timeline's start. Bar
   starts are where the harmony changes most often, which a pickup in the melody does
   not move.
3. Cut on the listed frames, then delete the export.

## 4. Review the reel

Whoever builds a reel knows the joke and cannot see it fresh. So a second agent,
[`reel-reviewer`](../.claude/agents/reel-reviewer.md), looks at the finished reel before
the person does. It starts without the conversation and never learns the idea.

```text
export ─► review folder ─► review ─► weigh ─► watch and post
builder        code       reviewer  builder       person
   ▲                                   │
   └───────── fix, at most twice ──────┘
```

1. Export the reel with its music as in [step 3](#3-find-the-beats).
2. Make the review folder:

   ```text
   hikepost reel check "<export.mp4>" [--caption "<file>"] [--sound "<sound.txt>"] [--json]
   ```

   It writes to `artifacts/reviews/<export>/`: frames with time stamps and the words heard,
   cuts, overlays that come just after one, black gaps and loudness, the caption, and as
   `criteria.md` the channel's own criteria from `artifacts/reel-criteria.md`. Everything
   runs on this Mac; the first run downloads the speech model, about 480 MB.
3. Correct `sound.txt` in the folder and run the command again. Speech recognition mishears
   songs and misses sounds, so add the song and the sounds that matter. Write what is
   heard, not what it is for. For a later export with the same sound, pass the corrected
   file as `--sound`.
4. Start `reel-reviewer` with the path of the folder and nothing else.
5. Compare its retelling with the idea, then weigh every no, every `null` and every
   proposed change:

   | The objection | What to do |
   |---|---|
   | Viewers would stumble there too | Fix it and have the new export reviewed. |
   | The reviewer lacked something viewers have: voice, melody, movement, a known song or trend | Set it aside and name what was missing. |
   | It questions a deliberate choice | Leave it to the person. |

   "It is meant differently" is no reason to set an objection aside: viewers do not know
   that either. The reviewer cannot hear the beat, so check that a fix leaves everything
   that sits on one in place.
6. Check the claims it lists against their sources.
7. Hand over the reel with the retelling, what was fixed, and what was set aside and why.
   If viewers would still miss the idea after two rounds, propose to drop it.

The review tells whether a reel is understood and where it is flawed. It does not predict
reach: on posted reels, strong and weak ones get the same answers. So it never holds a
reel back, and only `hikepost instagram insights`, read two days after posting, tells
what works.

## 5. File the reel

Everything needed to post a reel lies in one folder, `artifacts/reels/<state>/<number> <title>/`:

```text
open/        not posted yet
posted/      archive
shelved/     not going to be posted

caption.txt            caption for all platforms
tiktok.txt             only where TikTok gets another caption
youtube.txt            title in the first line; below it a description, only where it
                       differs from the caption
cover.jpg              the chosen cover; `cover (<variant>).jpg` while there is a choice
reel.mp4               the export, or reel.mov
extras/                everything else, such as earlier versions and song references
```

The number is the reel's number in Edits, at least two digits and an optional letter
(`43b`); a reel without one goes by its title. File names carry neither number, title nor
state, so they never change:

```text
hikepost reel list [--json]
hikepost reel mark "<number or full name>" open|posted|shelved [--json]
```

`list` names what a reel lacks and which files belong into `extras/`. `mark` moves the folder
with everything in it; marking it `open` again undoes that. Neither touches a platform.

After `mark`, rename the reel's project in Edits (`projects`, `renameProject`) to the name the
command prints, `<state> <number> <title>`, so that both places agree. A second project of the
same reel gets the same name with a suffix. The command cannot do this itself, since
`hikepost` has no Edits integration.

`artifacts/reels` may be a symbolic link, for example into a folder that another account on
the Mac can read.
