# Deploying the docs site

The site is served at https://ohmsynth.com. Cloudflare Workers Builds deploys it from this repo: Worker `mpe-sound-module-docs`, static assets only (no script), from `site/dist/`. Cloudflare Redirect Rules send `www.ohmsynth.com` and the old address, `soundmodule.mitchschwartz.co`, to the same page on `ohmsynth.com`. The Worker's settings are in `site/wrangler.jsonc`.

`npm run build` generates the `mpe.env` reference page from `config/mpe.env.example`, then builds the site. A broken internal link fails the build, and a failed build leaves nothing to deploy, so the last good version stays live.

No Cloudflare token goes in GitHub or on disk. Workers Builds holds its own connection to GitHub. The GitHub workflow `.github/workflows/docs-site.yml` only checks that the site builds; it never deploys.

`wrangler.jsonc` has no `account_id`, because this repo is public. Workers Builds deploys to the account it runs in.

## 1. Workers Builds settings

Worker `mpe-sound-module-docs` → **Settings** → **Build**, connected to `MitchSchwartz/MPE-Sound-Module`:

The production and preview tabs each keep their own copy of these settings: enter them in both. If a build keeps running with old settings after saving, disconnect the repo and connect it again.

| Setting | Value |
|---|---|
| Production branch | `main` |
| Root directory | `site` |
| Build command | `npm ci && npm run build` |
| Deploy command | `npx wrangler deploy` (Cloudflare's default; leave it) |
| Builds for non-production branches | On |
| Non-production branch deploy command | `npx wrangler preview` (Cloudflare's default; leave it) |
| Build watch paths: include | `*` (paths count from the root directory, so this is everything under `site/`) |
| Build watch paths: exclude | Cloudflare's pre-filled defaults are fine |

Node comes from `site/.node-version` (24). Wrangler is pinned in `site/package.json`, so `npx wrangler` uses that version.

The watch paths matter: without them, every push to the repo (appliance code included) would build the site. A change to `config/mpe.env.example` alone does not trigger a build, because the file is outside the root directory; the reference page built from it catches up on the next site build. Keep the root directory at `site`: at the repo root, Cloudflare finds the player's `requirements.txt` and fails trying to install it.

## 2. One-time setup

Mitch does these once, in the Cloudflare dashboard, on the account that holds the `ohmsynth.com` and `mitchschwartz.co` zones:

1. **Create the Worker from the repo.** **Workers & Pages** → **Create** → **Import a repository** → `MitchSchwartz/MPE-Sound-Module`. Name it `mpe-sound-module-docs` (it must match `name` in `wrangler.jsonc`), then enter the settings in section 1.
2. **Attach the custom domains.** A production deploy from `main` creates all three from the `routes` entry in `wrangler.jsonc`. If one is missing, add it by hand: Worker → **Settings** → **Domains & Routes** → **Add** → **Custom domain**. Keep all three attached: a Redirect Rule only runs for a hostname that Cloudflare proxies.
3. **Check workers.dev is off.** `"workers_dev": false` keeps production on the custom domains only. Preview URLs stay on, so each branch build gets its own `workers.dev` address.
4. **Add the redirects**, once `https://ohmsynth.com` is live. In each zone: **Rules** → **Redirect Rules** → **Create rule** → custom filter expression, then a **Dynamic** redirect, status 301, **Preserve query string** on. The target is the same in both: `concat("https://ohmsynth.com", http.request.uri.path)`.

   | Zone | When incoming requests match |
   |---|---|
   | `mitchschwartz.co` | `http.host eq "soundmodule.mitchschwartz.co"` |
   | `ohmsynth.com` | `http.host eq "www.ohmsynth.com"` |
5. **Spot-check.** The home page, one page per section, search, and the `mpe.env` page.

Until the site's source reaches `main`, there is nothing to deploy to production; branch builds will still upload preview versions.
