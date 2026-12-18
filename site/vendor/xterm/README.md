# xterm.js (terminal screen)

Used only by the Network Monitoring **switch terminal** (`site/network-monitoring/terminal.js`). Loaded on the
first use of a terminal, not with the page. It draws the screen and turns keys into text; it makes no network
requests of its own.

| File | From the npm tarball | SHA-256 of the file |
|---|---|---|
| `xterm.js` | `package/lib/xterm.js` of `@xterm/xterm` 6.0.0 | SHA-256 `14903579ff54664cd72f8e8699e6961a6272c21863ec1c3b118cdc8af5d4a972` |
| `xterm.css` | `package/css/xterm.css` of `@xterm/xterm` 6.0.0 | SHA-256 `854a7c0fb70e8b1a083c16797ab827299fb18744f5ad34f227b48337e33293c6` |
| `addon-fit.js` | `package/lib/addon-fit.js` of `@xterm/addon-fit` 0.11.0 | SHA-256 `ba3ea256ce0620a0992a197d6c9baea64823fc93d8da07a9e366ca9943c18527` |
| `LICENSE-xterm.txt` | `package/LICENSE` of `@xterm/xterm` 6.0.0 | |
| `LICENSE-addon-fit.txt` | `package/LICENSE` of `@xterm/addon-fit` 0.11.0 | |

Tarball integrity, checked before copying:

- [`@xterm/xterm` 6.0.0](https://www.npmjs.com/package/@xterm/xterm/v/6.0.0):
  `sha512-TQwDdQGtwwDt+2cgKDLn0IRaSxYu1tSUjgKarSDkUM0ZNiSRXFpjxEsvc/Zgc5kq5omJ+V0a8/kIM2WD3sMOYg==`
- [`@xterm/addon-fit` 0.11.0](https://www.npmjs.com/package/@xterm/addon-fit/v/0.11.0):
  `sha512-jYcgT6xtVYhnhgxh3QgYDnnNMYTcf8ElbxxFzX0IZo+vabQqSPAjC3c1wJrKB5E19VwQei89QCiZZP86DCPF7g==`

The files are unmodified. The source maps are not copied, so the last line of each `.js` file
(`//# sourceMappingURL=...`) points at a file that is not here; only the browser's developer tools ask for it.
`.gitattributes` marks this folder `-text`, so Git never changes the line endings. `tests/terminal.cjs` checks the
SHA-256 values above.

Globals: `xterm.js` sets `window.Terminal`; `addon-fit.js` sets `window.FitAddon` (the class is `window.FitAddon.FitAddon`).

Licence: MIT for both (Copyright (c) 2017-2019, The xterm.js authors; 2014-2016, SourceLair Private Company;
2012-2013, Christopher Jeffrey). See the two licence files.

To update: download the new tarballs from the npm registry, check each `integrity` against the registry, copy the
same files unmodified, and update the versions, the integrity values and the SHA-256 values above.
