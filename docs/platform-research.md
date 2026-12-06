# Platform integration research

Research checked 2026-11-01. Reconfirm versions, limits, scopes, and review
requirements directly in provider documentation immediately before implementing;
these APIs change frequently.

## Common decision

Use each platform's supported OAuth flow and documented JSON REST endpoint. Do
not use Playwright to sign in, collect session cookies, click publish controls, or
scrape HTML. The system browser is appropriate only for the OAuth consent page.

An API key by itself cannot post as a user to these platforms. Posting requires
delegated OAuth authorization. All three providers have different app-registration
requirements and may require app review/audit before public use.

## Instagram

Use Meta's Instagram API/Graph API for a professional Instagram account (Business
or Creator); a personal account is not a suitable publishing target. The expected
carousel path is: host JPEGs at reachable HTTPS URLs; create a media container per
child; create a `CAROUSEL` parent (2–10 children); wait for readiness; then call
the publish endpoint. The API's two-step container model is not an Instagram app
draft mechanism: calling publish makes the post live and an un-published
container expires. Therefore the POC's review happens locally, with an explicit
publish command only after approval.

Meta must retrieve image URLs, so a local folder is insufficient for export. The
media host is Backblaze B2 (chosen for hard daily spend caps, set to $0): a private
bucket and a bucket-restricted application key in the Keychain. `hikepost` uploads
under a random prefix, hands Meta download links that expire after one hour, and
deletes the files afterwards; a bucket lifecycle rule removes leftovers. Links
carry a token and are never logged. Sources: [B2 native API](https://www.backblaze.com/apidocs/introduction-to-the-b2-native-api)
and [caps and alerts](https://www.backblaze.com/docs/en/cloud-storage-data-caps-and-alerts).

Implement `instagram insights sync` as read-only: list owned media and fetch
media/account insight fields permitted for that account and media type, persist
raw normalized snapshots with their retrieval time, and expose them via JSON.
Do not calculate recommendations in the POC. Metric availability varies by media
type and API version, so the command should request only documented available
fields and retain the raw API field name.

Setup (chosen path: API setup with unified login): a Meta developer app in
development mode, connected to a business portfolio that holds the Instagram
Creator account and the app. A portfolio system user (role Employee) gets both
assets assigned and a never-expiring token with only the basic-profile and
content-publish permissions. No Facebook Page, OAuth redirect, or app review is
needed while only role holders use the app. `hikepost auth instagram` prompts for
the account ID and token, verifies them against `graph.facebook.com` (account
lookup and `content_publishing_limit`, which needs the publish permission), and
stores them in the Keychain. Revoke the token at the system user to cut access.

Sources: [Meta Instagram content-publishing guide](https://developers.facebook.com/documentation/instagram-platform/content-publishing), [Meta Instagram API documentation](https://developers.facebook.com/docs/instagram-api/), and [Instagram API Postman collection](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api).

## TikTok

Register a TikTok for Developers app, enable the Content Posting API, configure a
redirect URI, and request the smallest approved scopes. TikTok Login Kit is OAuth
2.0: after consent, exchange an authorization code for access and refresh tokens.
Their documentation states that a user access token is short-lived and its refresh
token must be rotated/stored securely.

For the desired review flow, use the Content Posting Upload capability, not Direct
Post. For photos, `/v2/post/publish/content/init/` with `post_mode=MEDIA_UPLOAD`
uploads a photo package and sends the creator an inbox notification to continue
editing/posting in TikTok. It supports up to 35 remote photo URLs but accepts only
`PULL_FROM_URL`; the URLs must be public and from a verified app domain/prefix.
Direct Post uses `video.publish`, requires an explicit creator choice of privacy
and interaction settings, and unaudited clients are limited to private viewing.
It is a later opt-in feature, not a default.

For read-only statistics, the `video.list` scope and `video/query` API can return
listed fields such as views, likes, comments, and shares for the authorized
creator's videos. Keep the metric sync command provider-specific and raw first.

Sources: [OAuth token lifecycle](https://developers.tiktok.com/docs/en/oauth-user-access-token-management), [photo upload/direct post](https://developers.tiktok.com/docs/en/content-posting-api-reference-photo-post), [upload product overview](https://developers.tiktok.com/products/content-posting-api/), [content-sharing requirements](https://developers.tiktok.com/docs/en/content-sharing-guidelines), and [video query](https://developers.tiktok.com/docs/en/tiktok-api-v2-video-query).

## YouTube Shorts (later)

YouTube is a video-only later phase: a Short is uploaded through the normal
YouTube Data API video upload route, not a separate "Shorts" publishing endpoint.
Use OAuth for a desktop application with PKCE and the minimum upload scope. An
upload can be created as `private` for review or `unlisted`; it can be scheduled
only while private. An API key is useful for public-data/quota use cases but not
for uploading on a user's channel.

Sources: [desktop OAuth with PKCE](https://developers.google.com/youtube/data/guides/auth/installed-apps) and [videos.insert reference](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert).

## API implementation boundary

Use `httpx` and explicit request/response models, not SDK wrappers. OAuth may use
a small, audited standards helper if it does not hide HTTP behavior; every
provider API call remains visible in one adapter module and testable with mocked
JSON responses. Never log request headers or the complete URL when it can contain
a signed URL.
