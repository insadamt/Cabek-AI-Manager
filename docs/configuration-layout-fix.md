# Manager configuration layout repair

This report records the form layout repair and browser checks. It depends on the Manager HTML and its shared form and responsive styles.

The fieldset legends were floated and styled as flex containers, while the simplified form removed the clearing description that followed them. The field grids could consequently flow alongside the legends instead of below them. Required markers were absolutely positioned over their labels, and the expanded folder chooser was positioned over the following form.

Legends now use normal fieldset flow, fieldsets can shrink with their container, required markers wrap with their label text, and the folder chooser takes space in the import panel. The existing minimalist styling and form controls remain in place.

## Verification

On an isolated Manager with fresh station state, Firefox 161 and Chromium 158 were run headlessly at inner viewport sizes 800×600, 1024×768, and 1920×1080. Overview, Settings, and Activity were opened with disclosure sections expanded. All 18 browser/page/size combinations had no document-level horizontal overflow or detected visible element overflow; Settings fieldsets had non-collapsed grids, legends above their grids, and no detected label or required-marker overlap. Screenshots were inspected for the Settings, Overview, and Activity layouts. The application table retains its intentional internal scrolling when needed.

The isolated run used empty service and installation data; it did not verify live station hardware, populated diagnostics, or a production installation. Focused HTTP tests and the Node UI state tests also passed.

## Manual checklist

- [ ] Open Overview, Settings, and Activity at the station's usual screen size.
- [ ] Expand the folder chooser and advanced settings; check labels and inputs remain visible and separated.
- [ ] Open the applications table and service diagnostics with real station data.
- [ ] Check keyboard navigation and form entry at a smaller window size.
