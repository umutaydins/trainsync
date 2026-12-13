# Hevy: where the API key is shown, and where a webhook is registered

- Depth: quick. Read on 2026-12-13. No key and no personal data were sent anywhere.

## Question

For P9.18 (`docs/tasks/P9.18-web-hevy.md`, scope item 1), the web app's Hevy card has to (a) link
the user to the page where Hevy shows their personal API key, and say whether Hevy Pro is needed,
and (b) tell the user in two steps where to paste the webhook URL and the header value that
trainsync hands out. The card may only state facts a source states.

## Findings

### (a) API key

- Hevy's OpenAPI document does not say where to get a key. It only defines the key as the
  `api-key` request header, and it links `https://hevy.com/plans` from the free-account routine
  limit. Verified, 2026-12-13: <https://developers.hevy.com/openapi.json>.
- The key is made on the Hevy website: "Go to hevy.com and sign in", "Open Settings, then
  Developer", "Click Generate API Key and copy the key it shows you". Verified (third party),
  2026-12-13: <https://www.fitnesssyncer.com/support/hevy>.
- The page URL is given as `https://hevy.com/settings?developer`. Search-result summaries of two
  third-party integration guides give it, but I did not open either page. Unverified:
  <https://docs.serval.com/sections/integrations/hevy>,
  <https://apis.io/security/hevy/hevy-authentication/>.
- Hevy Pro is needed: "Hevy currently offers its API to Hevy Pro subscribers only." Verified (third
  party), 2026-12-13: <https://www.fitnesssyncer.com/support/hevy>. Serval says the same, but that
  comes from a search summary only.
- The mobile app: no source I found gives a path in the app. Every source points to the website.

### (b) Webhook

- The OpenAPI document, as fetched, says nothing about webhooks. Verified, 2026-12-13:
  <https://developers.hevy.com/openapi.json>.
- No public source I found describes a webhook form in Hevy's settings, or its field labels.
- The closest source is the open-source `chrisdoc/hevy-mcp`. Its "create webhook subscription" tool
  takes `url` ("The webhook URL that will receive POST requests when workouts are created") and an
  optional `authToken` ("Optional auth token that will be sent as Authorization header in webhook
  requests"), and it says the endpoint must answer `200 OK` within 5 seconds. That is a programmatic
  subscription through the API, not a settings form. Inferred: I read only the search summary of
  <https://glama.ai/mcp/servers/chrisdoc/hevy-mcp/tools/create-webhook-subscription>, because the
  source files would not load.

## Open questions

- Whether `hevy.com/settings?developer` is the exact current URL. A signed-in Pro user can check it
  in a browser.
- Whether the Developer page also has a webhook form, and what its labels are. Whether Hevy sends
  the token as given, or with a `Bearer ` prefix.
- Whether the mobile app shows the key at all.

## Implications

### Frontend

- Step (a): link to `https://hevy.com/settings?developer` and tell the user to go to "Settings →
  Developer" on hevy.com. Do not name a path in the mobile app. Say that Hevy Pro is required, and
  link `https://hevy.com/plans`. The URL still needs one owner check in a browser before the card
  cites it as fact.
- Step (b): no source names a form or its labels, so the card cannot quote any. The options are
  for the lead to choose: (1) neutral copy, such as "on the same Developer page, add a webhook:
  paste this URL, and paste this value as the authorization header", once the owner has looked at
  the page and confirmed it; (2) the owner reads the real labels from the page, and they are added
  to this file before the copy is written.

### Backend

- The only description found says the token arrives as the `Authorization` header (third party,
  inferred). Compare it with how ADR 0040's webhook check reads the secret, prefix included,
  before the card says where to paste the value.
