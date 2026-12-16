# Professional Web Design Skill

A generated website must look deliberately designed, not like unstyled HTML with
a few colours added. Follow this for every HTML/CSS/JS project.

## Non-negotiables

1. Pick ONE art direction from `tokens.json`. Use its palette, type pairing,
   radius, spacing and motion. Do not change theme halfway through.
2. Every page: `<!DOCTYPE html>`, responsive viewport, meta description, one
   `<h1>`, `<header>` with navigation, `<main>`, `<footer>`. Shared stylesheet
   and shared script on every page.
3. Home page has at least 5 real sections. Inner pages at least 3.
4. Real, specific copy. No lorem ipsum, no "Welcome to our website", no
   placeholder left visible after scripts run.
5. Responsive at 390px, 768px and 1280px. Nothing may overflow sideways.
6. Buttons at least 40x40 on mobile. Every interactive element has a visible
   `:focus-visible` state.
7. CSS custom properties in `:root` for colour, type, spacing, radius, shadow.
8. Prefer gradients, layered shadows, SVG and geometry over remote images.
9. Motion is subtle: 300-700ms reveals, hover lifts, ambient glow. Respect
   `prefers-reduced-motion`.
10. Readable and navigable with JavaScript disabled.
11. Every interactive control must work: cart, filters, mobile menu, forms,
    checkout. A click that changes nothing in the DOM is a failure.

## Functional completeness

**Cart / order loop**
- `.add-to-cart` or `[data-add-to-cart]` on each product with `data-name`,
  `data-price`, `data-id`.
- `#cart-count` shows a number, never just the word "Cart".
- `#cart-items` gets one `<li>` per line: name, quantity, price, remove button.
- `#cart-subtotal` recomputes on every change.
- `#cart-empty` shown exactly when the list is empty.
- Cart survives reload via `localStorage["cart"]`.
- `#checkout-button` opens checkout; confirming the order also empties the cart
  (count 0, subtotal 0.00, empty state visible).

**Filters** - `[data-filter]` chips hide/show `.product-card` for real.

**Mobile nav** - `.nav-toggle` / `[data-nav-toggle]` is a real `<button>` with
`aria-expanded` and `aria-controls`, and it actually shows/hides the nav.

**Forms** - every form has a submit handler that writes a confirmation into the
DOM. No `action="#"` with no JS behind it.

## Design system

**Type scale**
- Display: `clamp(2.6rem, 6vw, 5.5rem)` / line-height 0.95-1.05
- H2: `clamp(2rem, 4vw, 3.2rem)`
- H3: `clamp(1.25rem, 2vw, 1.6rem)`
- Body: `1rem-1.125rem` / 1.6-1.75
- Label: `0.72-0.8rem` / uppercase / letter-spacing 0.14em

**Spacing**: 4, 8, 12, 16, 24, 32, 48, 64, 96, 128.
Sections use `padding-block: clamp(72px, 10vw, 132px)`.

**Layout**: `width: min(1180px, 92vw); margin-inline: auto;`

**Surfaces**: one raised card style, one flat section, one accent band. Use
borders and shadows together; do not stack five drop shadows.

## QA checklist

- Open every page at 390px and 1280px.
- Click every button and confirm a visible DOM change.
- Add two products, change quantity, remove one, checkout, confirm cart is empty.
- Tab through the page; focus is always visible.
- No horizontal scrollbar at any width.
- No console errors.
