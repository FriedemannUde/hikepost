# Platforms

Each platform is reached through its official API with delegated authorization,
never through a scripted browser, a login's cookies or scraped pages. The one exception
is [a single video behind a link](#a-video-behind-a-link).

## A video behind a link

`hikepost reel watch "<link>"` turns one public Instagram reel or TikTok video into a review
folder (see [the reel workflow](reel-workflow.md)) at `artifacts/inspiration/@<account>/<id>/`,
with its numbers in `<id>.json` beside it. No official API does this: Business Discovery needs
the account's name, reaches only its latest posts and withholds many videos, and TikTok has
none for other people's videos.

The command requests the page as a visitor without an account and reads the caption, the
counts and the video's address from the JSON in it. It needs neither browser nor login, does
not pose as a browser, and drops the part of the link that tells who shared it. One link
means one page and one video: there is no search and no list. The video is deleted once its
folder is written. Instagram shows visitors no views.

The JSON is undocumented. When a site changes it, the command says that the page shows no
video, and `platforms/shared_post.py` holds everything to adapt. Posts that need a login,
photo posts and videos over three minutes are refused.

## Instagram

Posts go through Meta's Instagram Graph API to a professional Instagram account
(Business or Creator); personal accounts cannot publish. A carousel takes these
steps: host JPEGs at reachable HTTPS URLs; create a media container per child;
create a `CAROUSEL` parent (2–20 children); wait for readiness; then call the
publish endpoint. The API's two-step container model is not an Instagram app draft
mechanism: calling publish makes the post live and an un-published container
expires. Review therefore happens locally, before publishing.

Meta must retrieve image URLs, so a local folder is insufficient for export. The
media host is Backblaze B2 (chosen for hard daily spend caps, set to $0): a private
bucket and a bucket-restricted application key in the Keychain. `hikepost` uploads
under a random prefix, hands Meta download links that expire after one hour, and
deletes the files afterwards; a bucket lifecycle rule removes leftovers. Links carry
a token and are never logged. Sources: [B2 native
API](https://www.backblaze.com/apidocs/introduction-to-the-b2-native-api) and [caps
and alerts](https://www.backblaze.com/docs/en/cloud-storage-data-caps-and-alerts).

Setup: a Meta developer app in development mode, connected to a business portfolio
that holds the Instagram Creator account and the app. A portfolio system user (role
Employee) gets both assets assigned and a never-expiring token with only the
basic-profile and content-publish permissions. No Facebook Page, OAuth redirect, or
app review is needed while only role holders use the app. `hikepost auth instagram`
prompts for the account ID and token, verifies them against `graph.facebook.com`
(account lookup and `content_publishing_limit`, which needs the publish permission),
and stores them in the Keychain. Revoke the token at the system user to cut access.

Insights need a second, read-only token. A system-user token from Business
Settings goes through Facebook Login, where media insights also require
`pages_read_engagement` and a Facebook Page linked to the account. Instagram API
with Unified Login serves media insights (views, reach, average watch time, skip
rate, shares, saves) without a Page, from the same host. Its token is a business
integration system-user token, generated in the app's use case "Manage messaging
& content on Instagram" under "API setup with Unified login" for the added
account; its expiry follows the login configuration. The configuration selects
`instagram_basic`, `instagram_manage_insights` and, to read comments,
`instagram_manage_comments`, which also allows replying, hiding and deleting
them; Unified Login always adds `instagram_manage_messages`, and generating
a token switches on "Allow access to messages" in the account's connected-tools
settings; switch it off in the Instagram app after each token, insights and
comments still work. `hikepost auth
instagram-insights` prompts for the account ID and token, checks that one
insight of the latest post can be read, and stores the token under its own
Keychain entry. `hikepost instagram insights` writes to
`artifacts/instagram-insights.json` the account's follower, following and post
counts, its totals over the last 30 days (views, reach also split into followers
and non-followers, accounts engaged, interactions, profile views, follows and
unfollows), and the lifetime metrics of every post; posts Meta keeps no insights
for are listed without metrics. Meta accepts at most 30 days per account request,
keeps media insights for two years, delays data up to 48 hours, and withholds some
metrics, follows and unfollows among them, from accounts under 100 followers.

The insights token also reads other professional accounts through Business Discovery:
followers and the latest posts, with views for reels. `hikepost instagram
inspiration` compares each reel with the median of its account's other recent reels,
so an idea that carried a small account ranks above a large account's routine
reach. It reads the usernames in `artifacts/inspiration-accounts.txt` and writes the
strongest outliers to `artifacts/inspiration/<date>.md`. Meta's view counts include
paid views, so a reel with less than a quarter of its account's usual likes per view is
listed apart as probably promoted. Skip rate, watch time, shares and saves exist only
for one's own account. Reels younger than two days
wait for the next run; run weekly, the default window covers each reel once. Meta
shows no personal or age-gated accounts and offers no search for accounts; hashtag
search needs app review and returns no views.

`hikepost instagram watch <account>` shows how such reels work: it turns the most
viewed ones among the account's 50 latest posts into review folders (see [the reel
workflow](reel-workflow.md)) below `artifacts/inspiration/@<account>/`. Views and likes
go to `reels.json` next to the folders, so a reviewer judges a reel without knowing
them. Meta leaves the video out for licensed music and where the owner has turned
downloads off; such reels are listed without a folder. Media links are signed: they are
never shown, fetched only from Meta's own hosts and without the token. The video is
deleted once its folder is written.

Sources:
[media insights](https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights/),
[account insights](https://developers.facebook.com/documentation/instagram-platform/api-reference/instagram-user/insights),
[Unified Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login)
and [Business Discovery](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-facebook-login/business-discovery).

Sources: [Meta Instagram content-publishing guide](https://developers.facebook.com/documentation/instagram-platform/content-publishing), [Meta Instagram API documentation](https://developers.facebook.com/docs/instagram-api/), and [Instagram API Postman collection](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api).

## TikTok

Reels reach TikTok through [Buffer](https://buffer.com), a scheduling service that TikTok
lets publish and whose own API is open to every customer. TikTok's Content Posting API
does not suit this tool: its guidelines reject tools that only serve accounts the
developer manages, and an unaudited app posts privately only.

Setup: create a Buffer account and connect the TikTok account there. The free plan is
enough; it holds ten scheduled posts per channel. In Buffer's settings under "API", create
a personal key with the permissions `account:read`, `posts:read`, `posts:write` and
`assets:write`. `hikepost auth tiktok` prompts for the key, looks up the TikTok channel,
and stores the key in the Keychain. Keys expire after a year at the latest; delete one in
Buffer to cut access.

`hikepost tiktok upload` hands a finished reel with its caption to Buffer. With `--at`,
Buffer posts it at that time, with `--now` at once; without either, it stays a draft that
the author publishes in Buffer. A caption that a draft, scheduled or sent post already has is refused, so a
repeated run posts nothing twice. So is a paused or disconnected channel, whose posts
would wait unnoticed. TikTok turns the hashtags into links. The reel carries
its own sound, since the API cannot add a song from TikTok's library. Its cover is a frame
of the video, the first one or the one at `--cover-at`; Buffer takes no image.

`hikepost tiktok update` changes a scheduled post, found by its caption: `--at` moves it,
`--now` posts it at once and `--cover-at` chooses another cover. The rest stays as it is. A
post that is already on its way cannot be changed. With `--now`, both commands wait until
TikTok has the post, usually one to two minutes, and show its link. If that takes longer,
the post is still under way, and sending it again could post it twice.

`hikepost tiktok insights` reads views, reach, reactions, comments, shares, the average
time watched in seconds and the total in minutes of every sent post, including those
uploaded in the TikTok app, and writes them with the video's length to
`artifacts/tiktok-insights.json`. Buffer's free plan reaches back about 30 days, so the
command keeps the posts already in that file; run it at least once a month. Buffer reads
TikTok once a day and TikTok lags one to two days; a post not read since it went live is
listed without metrics, and a metric TikTok has not reported yet is 0. Retention curve,
traffic sources and audience exist only in TikTok Studio.

Carousels are uploaded by hand: `hikepost tiktok export` writes the photos and caption
locally and calls no API. A photo post takes up to 35 JPEG/WebP images and no videos, so
the export uses stills, and its music is added in the app. The slides stay 4:5, which fits
between the app's controls and crops less than 9:16.

Sources: [content-sharing requirements](https://developers.tiktok.com/docs/en/content-sharing-guidelines),
[photo post](https://developers.tiktok.com/docs/en/content-posting-api-reference-photo-post),
[Buffer and TikTok](https://support.buffer.com/articles/using-tiktok-with-buffer-oGEroY9Of2),
[Buffer posts](https://developers.buffer.com/guides/posts-and-scheduling.html),
[Buffer post metrics](https://support.buffer.com/en-us/articles/understanding-sent-post-metrics-within-buffers-publish-dashboard-kppgBDLK6y) and
[Buffer uploads](https://developers.buffer.com/guides/hosting-media.html).

## YouTube

`hikepost` reaches a channel through the YouTube Data API with Google's sign-in for
desktop apps: the system browser, a redirect to a listener on `127.0.0.1`, PKCE and a
state value. It requests `youtube.upload`, `youtube.readonly` and
`yt-analytics.readonly`; none of them can edit or delete a video.

Setup, signed in with the Google account that owns the channel: create a Google Cloud
project and a desktop-app OAuth client on the [Personal mode
page](https://console.cloud.google.com/auth/overview/personal), then enable the YouTube
Data API v3 and the YouTube Analytics API in that project. Personal mode admits only
the account that created the project and needs no app verification. An External app
does not fit: in testing its access expires after seven days, and publishing it
requires a homepage and a privacy policy.

`hikepost auth youtube` prompts for the client ID and secret unless they are stored
(`--new-client` replaces them), opens the browser, looks up the channel, and stores
client and refresh token in the Keychain. Revoke the access in the Google account
under "Third-party apps & services".

`hikepost youtube upload` sends a finished reel with title and description as a private
video; YouTube shows vertical videos of up to three minutes as Shorts. The author checks
the text and YouTube's copyright result in YouTube Studio and publishes there. A title
that the channel already has is refused, so a repeated run uploads nothing twice. The
upload declares the video as not made for kids. The API cannot add a song from the
Shorts library. A custom thumbnail (`--thumbnail`, or `hikepost youtube thumbnail` for an
uploaded video) needs a channel verified by phone and is set once YouTube has processed
the video. The API is free of charge and allows 100 uploads a day.

`hikepost youtube insights` writes to `artifacts/youtube-insights.json` the subscriber
count and, for every video, the current views, likes and comments from the Data API and
the lifetime report of the Analytics API: engaged views, average watch time in seconds
and percent, shares, subscribers gained and lost. YouTube counts a view when a Short
starts and an engaged view when it plays past the first frame; watch time refers to
engaged views. The API has no skip rate; YouTube Studio shows how many viewers stay.
Reports lag the counters by days, so each carries its own view count; a video
without a report is listed without analytics.

Sources: [resumable upload](https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol),
[quota](https://developers.google.com/youtube/v3/determine_quota_cost),
[OAuth for desktop apps](https://developers.google.com/youtube/v3/guides/auth/installed-apps),
[Analytics metrics](https://developers.google.com/youtube/analytics/metrics)
and [Personal mode](https://support.google.com/cloud/answer/15544987#personal-mode-onboarding).
