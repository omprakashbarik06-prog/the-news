# Fonts shipped with paperd

Bundling these is not decoration. The renderer used to read the body face from
`/usr/share/fonts/`, so the face depended on the machine: a developer's box has Noto
Serif, a GitHub runner does not, and the chain fell through to Liberation Serif. The
same copy was then set in different type, measured differently and laid out
differently - which is how a test that passed locally failed on CI with "body stops
665pt short". The edition itself, not just the test, depended on which machine built it.

The rule now: a face in this directory wins over any system copy, so a checkout renders
identically everywhere. The vendored files are the faces the pages were tuned against.

| File | Family | Licence |
|---|---|---|
| NotoSerif-{Regular,Bold,Italic}.ttf | Noto Serif | SIL Open Font License 1.1 |
| NotoSans-{Regular,Bold}.ttf | Noto Sans | SIL Open Font License 1.1 |
| UnifrakturMaguntia-Book.ttf | UnifrakturMaguntia | SIL Open Font License 1.1 |
| PirataOne-Regular.ttf | Pirata One | SIL Open Font License 1.1 |

The SIL OFL permits redistribution, including inside a package, provided the licence
travels with the fonts and they are not sold on their own. This file is that notice.
