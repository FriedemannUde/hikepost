# Concept

## Purpose

A good post about a hike means choosing photos, drawing the route, writing the caption
and checking the facts. `hikepost` does the repetitive part locally and leaves the
decisions to the author.

## Principles

- **Nothing goes online by itself.** Publishing needs an approved post and an
  explicit confirmation, and is never a side effect of another command.
- **The author checks the facts.** Distance and elevation come from the GPX track or,
  where the author sets them, from `input/route.json`; the model is instructed to take
  everything else from the notes or EXIF data. It lists what it is unsure about, and
  code flags figures without evidence. These hints support the review; they cannot
  catch every invented statement.
- **Walking time is never stated.** It depends too much on the walker.
- **AI interprets, code decides.** A model proposes caption, slide order and crops as
  structured data; validation and rendering are deterministic.
- **Originals stay untouched.** Every run works on a snapshot of the input.

## The carousel

A carousel has 2–20 slides in 4:5. By default the strongest photo opens it, the route
slide follows, and a Komoot flyover video (file name contains "komoot") closes it.
Without a GPX export a Komoot screenshot serves as route slide; without either, the
post is a photo story.

A route that ends within 100 m of its start height, a loop or out-and-back, shows one
"Höhenmeter" figure; any other shows ascent and descent.

Photos are converted from their embedded profile (Display P3 on an iPhone) to sRGB,
the space the platforms assume. Photos and videos share one colour look, with a
strength per slide. Photos are not retouched individually. Videos last 3–60 s and are only cropped or fitted, trimmed of
a black outro and encoded.

## Plans

- Read-only statistics from Instagram and TikTok.
- Upload reels to YouTube Shorts as private videos and read their statistics.
