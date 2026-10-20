# frontend

Next.js chat-first app, built as a static export for Cloudflare Pages:
Supabase sign-in, a streaming chat, and route cards that open in place with
their own MapLibre map and altitude profile.

## Run

```bash
npm ci
cp ../.env.example .env.local   # keep only the NEXT_PUBLIC_* lines
npm run dev                     # http://localhost:3000
npm test                        # vitest — pure logic and components, no browser
npm run build                   # also type-checks the whole app
```

It needs the gateway running on `NEXT_PUBLIC_GATEWAY_URL` (default
`http://localhost:3001`). Without Supabase configured, the app renders and warns
in-page; requests will be rejected by the gateway with 401, which is correct.

## Boundaries

- **The gateway is the only host this app talks to** (`lib/api.ts`). There is no
  code path to the backend, Neo4j, or OpenAI.
- **Only the Supabase anon key belongs in `NEXT_PUBLIC_*`.** The service-role and
  OpenAI keys are backend-only; a `NEXT_PUBLIC_` prefix ships a value to every
  visitor's browser.
- **No Next.js server features** (route handlers, SSR, middleware): the build is
  a static export, so the same code can be wrapped as an Android app.
- **The card shows what the route document says.** A drawn route carries its
  line inline with the answer; a saved route's line comes from
  `/routes/{id}/geojson` and its detail from `/routes/{id}/detail`.

## Layout

| Path | Role |
|---|---|
| `lib/sse.ts` | Incremental SSE parser — handles frames split across arbitrary network chunks (the subtle part; heavily tested) |
| `lib/api.ts` | Typed gateway client: chat stream, route lines and details, favorites, feedback, auth error mapping |
| `lib/format.ts` | Metres/minutes → human units. The only place conversion happens |
| `lib/useRouteLines.ts`, `lib/useRouteDetails.ts` | A card's map line and saved-route detail, each fetched once |
| `components/ChatPanel.tsx` | Conversation state, streaming updates, cards opened in place |
| `components/LoopCard.tsx` | A drawn or saved route: figures, grades, profile, map, sources, feedback |
| `components/CardMap.tsx`, `components/MapView.tsx` | An open card's own map, OSM raster tiles, fitted to its line |
| `components/MapChrome.tsx` | The altitude profile with the surface band beneath it |
| `components/FavoritesView.tsx` | Saved routes, rendered as the same cards |
| `components/TrailCard.tsx` | Trail summary with difficulty, time, hazards, features |
