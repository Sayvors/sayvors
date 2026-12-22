# Sayvors Review Landing — UI Prototype

Standalone, interactive design prototype for the Sayvors-hosted review page opened from a personalized review-request link (WhatsApp / email / MCP / QR).

**Open the prototype:** `docs/design/review-landing/index.html` (no server needed).

## Direction — Doodle Scrapbook

A warm, hand-illustrated thank-you card taped into a neighbourhood café scrapbook. Paper stock, charcoal-brown ink, one marigold accent, hand-drawn star/doodle linework, and a single taped card carrying the whole interaction.

- **Display type:** Young Serif
- **UI text:** Instrument Sans
- **Palette:** cream paper `#f3ead8`, warm white `#fffaf0`, ink `#2b2118`, marigold `#e9a21b`
- **Radius:** 28px throughout; soft near/far paper shadow; no gradients, no glass, no emoji icons

## Flow & states

| State | What the customer sees |
|---|---|
| Idle | Location cover image, business name + location, five hand-drawn centre stars, prompt “How was your visit?” |
| 3★ / 4★ / 5★ | Stars pop to marigold, a hand-stamped `N/5 thank you` badge rotates in, 3 copy-ready starter lines appear (or a clean CTA-only layout if the location has no suggestions configured), then **Continue to Google** |
| 1★ / 2★ | Private feedback form (“What could we do better?”) sent to the business; no Google redirect in this flow |
| Feedback validation | Inline error beneath the textarea, preserving typed text; textarea gets focus and error ring |
| Feedback sending | Submit button becomes busy (“Sending…”), layout stays stable |
| Feedback success | Dashed hand-drawn check mark + “Thank you for being honest.” confirmation |
| No suggestions fallback | Stamp + short copy + Google CTA only (`?nosuggest=1` preview; production when a location has no suggestion set) |
| Back / undo | “Choose another rating” resets the panel and restores star focus |

Keyboard support: radiogroup arrow keys change the rating; focus-visible rings are present on every control; touch targets are 44–52px; motion respects `prefers-reduced-motion`.

## Data hooks for implementation

- `business name`, `location line`, `cover image`, `suggestions[rating]`, and `googleReviewUrl` are token/location-driven. The prototype uses **Aster Coffee, Olaya St, Riyadh** and a custom SVG storefront illustration as the mock location photo.
- Each suggestion copies its text to clipboard when tapped. Production should populate suggestions per location/rating from backend config and keep `googleReviewUrl` from the location’s Place ID / Maps URL.
- Feedback submit is simulated in the prototype (`650ms` busy state). Production posts the rating + note server-side against the review-request/location token before showing the success state.
- The existing review-request click route can hand off to this page instead of redirecting straight to Google; attribution remains tied to the same request token.

## Screenshots

Rendered previews live in `docs/design/review-landing/screens/`:

- `desktop-idle.png` — 1440×900 desktop composition with side scrapbook slips
- `mobile-idle.png` — 390px idle state
- `mobile-4star.png` — 4★ suggestions + copy state
- `mobile-4star-selected.png` — selected/copied suggestion feedback
- `mobile-2star-feedback.png` — 2★ private feedback form
- `mobile-2star-error.png` — validation error
- `mobile-2star-success.png` — submitted confirmation
- `mobile-3star-no-suggestions.png` — fallback with no suggestion list

## Design checks

- Spacing uses the shared 4px-based token scale; type scale is one 1.333 ratio.
- Body ink contrast meets AA; error state uses a dedicated error token only where needed.
- Interactive controls include hover, active, focus-visible, selected/checked, disabled/busy states.
- Verified visually at 1440px and 390px via Playwright screenshots.
