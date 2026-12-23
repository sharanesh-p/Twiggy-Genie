# Twiggy Genie — Bugs Found and Fixed (Full-Application QA)

**Date:** 2026-12-23  
**Base Commit:** `e72eaf0a805a57a8e3097e460379683b7efe4a50`  
**Verification Note:** Every bug marked **FIXED** below has a matching regression test or live browser re-verification result observed during this QA pass. Known M3 dependencies and unverified PostgreSQL checks are listed separately under **Unresolved Issues & Dependencies**.

---

## Fixed Defects

### High Severity

#### BUG-01 — Private cart, orders, and chat state leaked across logout / account switches + stray unauthenticated 401 calls
- **Description:** Logging out or switching accounts did not immediately clear `cart`, `orders`, `messages`, `sessionId`, or `pendingConfirmation` in React state, and signed-out page loads still fired requests to `/api/cart/me` and `/api/orders/me`.
- **Reproduction:** Sign in as User A with an item in cart → sign out → open `/cart` → User A's private item could remain visible briefly or unauthenticated `401` calls fired.
- **Root Cause:** `AppContext.jsx` lacked a `clearPrivateState()` helper invoked on `logout()`, `login()`, and `register()`, did not clear expired tokens on `401`, and `refreshCart()`/`refreshOrders()` did not check `getStoredAccessToken()` before fetching.
- **Fix:** Added `authInitialized`, `makeEmptyCart()`, and `clearPrivateState()` in `frontend/src/context/AppContext.jsx`; cleared private state on auth transitions and expired `401` responses; short-circuited `refreshCart()`/`refreshOrders()` when no token is stored; added Sign In / Create Account prompts on `CartPage.jsx` and `OrdersPage.jsx`.
- **Verification:** `frontend/src/test/LoginAndQAFlows.test.jsx` (`redirects already-authenticated user away from /login and clears private cart/orders on logout`) and live browser network check (`GET /api/cart/me` and `GET /api/orders/me` not called when signed out; zero `401`s).

### Medium Severity

#### BUG-02 — Unescaped SQL LIKE wildcards (`%`, `_`) in restaurant and dish filters
- **Description:** Searching `"%"` or `"_"` in restaurant search or cuisine filters returned all 120 restaurants instead of matching literally.
- **Reproduction:** `GET /api/restaurants?search=%` or `GET /api/restaurants?search=_` against the seeded official DB.
- **Root Cause:** `backend/app/services/restaurant_service.py` interpolated raw user strings into `.ilike(f"%{raw.strip()}%")` without escaping `\`, `%`, or `_`. Also whitespace-only search strings were not guarded.
- **Fix:** Added `_escape_like_term()` with `escape="\\"` across `.ilike(...)` filters in `restaurant_service.py` and guarded blank/whitespace inputs.
- **Verification:** `backend/tests/test_qa_journeys.py::test_search_wildcard_escaping_typo_tolerance_and_preview_invalidations` passed.

#### BUG-03 — AccountPage used undefined `.page-shell` CSS class, clipping content without scrolling
- **Description:** `AccountPage.jsx` rendered with `.page-shell`, which did not exist in `global.css`, preventing normal page scrolling inside the `height: 100vh; overflow: hidden` app shell.
- **Reproduction:** Open `/account` when signed in (summary + edit profile exceeds viewport height).
- **Root Cause:** Missing layout wrapper classes `.page-scroll > .page-container`.
- **Fix:** Switched `AccountPage.jsx` to `.page-scroll > .page-container`, separated Sign In into standalone `/login` (`LoginPage.jsx`), added responsive `.form-row-2col`, and preserved registration, all 4 diets (including `eggetarian`), allergens, budget, city, delivery address, and logout.
- **Verification:** Live browser QA on `/account?mode=register` and authenticated `/account` across all 5 viewports (`1440×900` to `360×740`) + `App.test.jsx`.

#### BUG-04 — Mobile topbar squished/clipped off top of viewport on `/` at `360×740`
- **Description:** On `360×740` mobile screens, opening `/` (Chat page) clipped the top ~50px of `header.mobile-topbar`, leaving only ~8–10px of the hamburger icon and logo visible.
- **Reproduction:** Load `http://127.0.0.1:4173/` at `360×740`.
- **Root Cause:** `.mobile-topbar` lacked `flex-shrink: 0;` and `.chat-layout` used `height: 100%;` instead of `flex: 1; min-height: 0;` inside the flex column `.main-area` (`height: 100vh`).
- **Fix:** Added `flex-shrink: 0;` to `.mobile-topbar` and `.chat-header-bar`, switched `.chat-layout` to `flex: 1; min-height: 0;`, and added `min-height: 0;` on `.chat-messages` in `frontend/src/styles/global.css`.
- **Verification:** Live browser re-verification at `360×740` (`steps/555`) and `390×844` (`steps/578`) — full-height topbar cleanly visible with zero clipping.

#### BUG-05 — Missing timeout handling in frontend API client + `options` spread clobber risk
- **Description:** Hanging backend requests left the UI waiting indefinitely; passing custom `headers` or `signal` in `options` could overwrite the merged `Authorization` header or timeout signal because `...options` was spread last.
- **Reproduction:** Inspect `frontend/src/services/api.js` `request()`.
- **Root Cause:** No `AbortController` timeout and incorrect spread ordering.
- **Fix:** Added `DEFAULT_TIMEOUT_MS = 15000` with `AbortController` returning `ApiError(..., 0, 'timeout')`, and destructured `headers`, `signal`, `timeoutMs`, and `token` before merging `...fetchOptions`.
- **Verification:** Frontend Vitest suite (`12/12`) + `vite build` passed.

#### BUG-06 — Egg (`eggetarian`) dishes mislabeled as red `Non-Vegetarian` on cards & cart
- **Description:** `DietaryDot` only checked boolean `isVegetarian`, displaying `egg` dishes from the official dataset as red `Non-Vegetarian` dots instead of distinct `Eggetarian`.
- **Reproduction:** Open any restaurant menu containing `veg_type: "egg"` items (e.g., `Tiffin Express 76` → `Egg Curry`).
- **Root Cause:** `Icons.jsx`, `MenuItemCard.jsx`, and `CartPanel.jsx` ignored `veg_type`.
- **Fix:** Updated `DietaryDot` to accept `vegType` (`veg`, `egg`, `nonveg`), added `.dietary-mark.egg` (`#b45309`) in `global.css`, passed `vegType` in `MenuItemCard.jsx` and `CartPanel.jsx`, and surfaced official dataset metadata (`Jain`, `Spice X/5`, `prep_minutes`, `rating`, `allergens`).
- **Verification:** `frontend/src/test/LoginAndQAFlows.test.jsx` (`shows Egg (Eggetarian) indicator distinctly on MenuItemCard`) and live browser check on `Tiffin Express 76` menu.

#### BUG-07 — `RestaurantsPage` search input allowed >150 chars (`422` from `food-search`) and conflated `is_open`
- **Description:** Typing >150 chars in the search input caused `food-search` to return `422`, and the UI lacked an independent `Open only` (`is_open`) filter and `Min ₹` input.
- **Reproduction:** Submit >150-char search query on `/restaurants`.
- **Root Cause:** Missing `maxLength={150}` on `#restaurant-search-input`, missing `isOpen` param in `api.listRestaurants()`.
- **Fix:** Added `maxLength={150}`, `isOpen` filter param in `api.js` and `RestaurantsPage.jsx`, `Min ₹` input, and inline `Sign In` button (`state: { from: location }`) on `401` add-to-cart errors.
- **Verification:** Frontend Vitest suite (`12/12`) + live browser QA.

#### BUG-08 — Missing checkout safeguards in `CartPage` on account switch & duplicate submits
- **Description:** Switching accounts could retain a stale `address`, `preview`, or `checkoutMsg`; rapid double-clicks during preview/placement were unguarded.
- **Reproduction:** Switch account while `/cart` has state or double-click `Preview Order` / `Confirm & Place Order`.
- **Root Cause:** Missing `useEffect` reset keyed on `authUser?.user_id` / `delivery_address`, and missing `if (checkoutBusy) return;` guard.
- **Fix:** Reset `address`, `preview`, and `checkoutMsg` when `authUser?.user_id` or `delivery_address` changes; added duplicate-submit guards; added unauthenticated Sign In / Create Account prompt.
- **Verification:** Live browser QA (`qa_browser@example.com` checkout → `Order #1` placed and persisted) + `LoginAndQAFlows.test.jsx`.

### Low Severity

#### BUG-09 — Chat composer placeholder clipped with scrollbar on `390×844` and `360×740`
- **Description:** Empty `#genie-chat-input` placeholder (`"Ask Genie for restaurants, menus, cart updates, or orders..."`) wrapped to 3 lines inside `min-height: 62px`, clipping `"orders..."` and showing a scrollbar.
- **Fix:** Shortened placeholder in `ChatPage.jsx` to `"Ask Genie for dishes, menus, or orders..."` and raised mobile `.chat-input` `min-height` to `66px`.
- **Verification:** Live browser re-verification at `360×740` (`steps/555`) and `390×844` (`steps/578`).

#### BUG-10 — Mobile navigation drawer lacked close button and `Escape` handler (plus desktop specificity fix)
- **Description:** On mobile viewports, the slide-over nav drawer could not be closed via `Escape` and lacked an `X` button. An initial `.sidebar-close-btn { display: none; }` fix was overridden on desktop by `.icon-btn { display: inline-flex; }` (equal specificity, declared later).
- **Fix:** Added `CloseIcon` button (`aria-label="Close navigation menu"`) and `Escape` `keydown` handler in `Sidebar.jsx`; increased selector specificity to `.icon-btn.sidebar-close-btn` in `global.css`.
- **Verification:** `LoginAndQAFlows.test.jsx` (`closes mobile navigation drawer via Close button and Escape key...`) and live browser re-verification (`steps/619` desktop hidden, `steps/628` mobile visible).

#### BUG-11 — Minor UX, typo, validation, and polish defects
- **Missing adjacent-swap typo tolerance (`"biriyni"`):** Added `"biriyni": "biryani"` and adjacent-transposition check in `_levenshtein_one()` (`restaurant_service.py`). Verified by `test_qa_journeys.py`.
- **Open-redirect hygiene:** Guarded redirect target resolvers in `LoginPage.jsx` and `AccountPage.jsx` against protocol-relative `//` URLs.
- **Cart `+` stepper not disabled at max `50`:** Disabled `+` when `item.quantity >= 50` in `CartPanel.jsx`. Verified by `LoginAndQAFlows.test.jsx`.
- **Singular/plural cart badge (`"1 items"`):** Changed to `{n} {n === 1 ? 'item' : 'items'}` in `CartPanel.jsx`. Verified by `LoginAndQAFlows.test.jsx`.
- **Raw `city_center_estimate` enum in preview ETA:** Added `formatEtaSource()` in `CartPage.jsx`.
- **`?mode=register` stayed in URL after registration:** `AccountPage.jsx` now calls `navigate(target || '/account', { replace: true })`.
- **Truncated placeholders on `/restaurants`:** Shortened/widened Cuisine, City, and `Spice 0–5` inputs. Re-verified in live browser (`steps/585`, `steps/591`).
- **`/login` focus outline touching `?`:** Added `.auth-footer-links .auth-link { margin-left: 4px; }` and padding in `global.css`. Re-verified in live browser (`steps/642`).
- **`select` font inheritance:** Added `select` to `button, input, select, textarea { font-family: inherit; }` in `global.css`.

#### BUG-12 — Client-side allergen input did not deduplicate entries before registration/profile save
- **Description:** Entering `" Peanut , dairy , peanut "` in `SignupPage` / `AccountPage` sent duplicate `"peanut"` entries to `/api/auth/register`.
- **Reproduction:** Submit `/signup` with duplicate allergens in `LoginAndQAFlows.test.jsx`.
- **Root Cause:** `parseAllergensInput()` split, trimmed, and lowercased strings without deduplicating.
- **Fix:** Updated `parseAllergensInput()` in `frontend/src/utils/authRedirect.js` to deduplicate via a `Set`, matching backend `_normalize_allergens`.
- **Verification:** `frontend/src/test/LoginAndQAFlows.test.jsx` (`supports standalone /signup with full validation...`) passed.

#### BUG-13 — Potential top-clipping on tall standalone auth cards (`/signup`) inside flex container
- **Description:** Using `align-items: center` on `.auth-standalone-shell` could clip the top of taller auth cards (`/signup`) above `scrollTop = 0` on shorter viewports (`360×740`, `1366×768`).
- **Fix:** Switched `.auth-standalone-shell` to `flex-direction: column; overflow-y: auto;` and used `margin: auto;` on `.auth-standalone-card` (with `.wide` `max-width: 560px` for `/signup`).
- **Verification:** Live browser check confirmed `/signup` top is unclipped and scrolls cleanly to submit/footer links at `360×740` and `1366×768`.

---

## Unresolved Issues & Dependencies

| ID | Severity | Description | Why Unresolved / Next Stage |
| --- | --- | --- | --- |
| UNR-01 | **High (Known M3 Dependency)** | 7 backend AI/chat tests (`test_ai_chat.py` ×3, `test_chat_persistence.py` ×1, `test_e2e_integration.py` ×1, `test_gemini_provider.py` ×2) and 2 MCP tests (`test_full_cart_and_order_flow_via_mcp`, `test_mcp_error_handling_invalid_unavailable_and_ownership`) fail because MCP tool calls do not yet forward a Bearer JWT to the M2-authenticated commerce backend (`Authentication required. Provide a Bearer token.`). | Explicitly deferred to **M3** (authenticated MCP server & `preview_order` tool). Do not weaken REST authentication to bypass. |
| UNR-02 | **Medium (Environment Blocker)** | Real PostgreSQL migration, 6-way concurrent checkout, 6-way concurrent cart, and API integration tests (`backend/tests/test_postgres_integration.py`) could **not** execute locally because Docker, `podman`, WSL distros, local `psql`/`postgres`/`initdb`/`pg_ctl`, and `TEST_POSTGRES_URL` are unavailable on this Windows host. | Repeatable `@pytest.mark.postgres` suite + `scripts/run_postgres_tests.py` are ready (`4 skipped`). Run against a disposable local Docker PostgreSQL or isolated staging DB before production migration; never point at Render production PostgreSQL. |
| UNR-07 | **Low (Polish)** | Minor visual alignment differences noticed on live browser sweep: `Dietary Preference` `<select>` renders slightly taller than adjacent `City` `<input>` on `/signup` and `/account`; `Sign Out` aligns to right edge of wider header container; mismatched password error copy renders both in top `role="alert"` banner and inline under Confirm Password. | Non-blocking cosmetic polish items. |
| UNR-03 | **Low (Polish)** | Brief initial flash of `"MCP: Disconnected"` in the sidebar while `/api/chat/health` is still in flight on first page load. | Minor cosmetic loading state; could show `"Checking..."` in a future UI polish pass. |
| UNR-04 | **Low (Polish)** | Status casing differs slightly between cart toast (`"Order #1 placed (PLACED)."`) and `/orders` pill (`"Placed"`), and checkout button text is `"Confirm & Place Order"`. | Non-blocking cosmetic inconsistency. |
| UNR-05 | **Low (Security / Scope)** | Prototype browser `user_id` (`genie_user_...`) for unauthenticated chat sessions is still unauthenticated; `3` official dataset restaurant descriptions (`id=58, 23, 118`) contain prompt-injection-like text (safe in React plain text, not yet guarded by M5 AI safety policies). | Out of scope for this QA task; addressed in M3 (chat/MCP auth) and M5 (AI safety guardrails). |
| UNR-06 | **Low (Tooling Limitation)** | Exact JS `document.documentElement.scrollWidth / window.innerWidth` numbers could not be queried in the browser subagent because `evaluate_script` is blocked by user policy. | Responsive overflow was checked visually across all 5 viewports at `deviceScaleFactor: 1.25` with CSS box widths inspected via `get_css_styles`. |
