# Vendored fonts

## UnifrakturMaguntia-Book.ttf — the masthead (chosen)

The New York Times nameplate is a **custom blackletter**, set since the paper's
founding in 1851. The closest commercial match is **Engravers' Old English BT**,
which is Bitstream/Monotype's — licensed, not shippable here.

**UnifrakturMaguntia is the chosen face**: a lighter OFL blackletter, which suits a
paper whose brief is austere and whose wit is meant to be quiet. Set at 58 pt it
holds the top of the page without shouting, which the heavier cuts could not.

## PirataOne-Regular.ttf — the heavier fallback

Kept in the tree because it is the closest free face to Engravers' Old English BT on
the two properties a nameplate needs: **even stroke weight** and a **compact, black
setting**.

| Face | Verdict |
|---|---|
| **UnifrakturMaguntia** | **Chosen** — lighter, even, elegant; suits the austere brief |
| Pirata One | Heavier and blacker; kept as the fallback |
| UnifrakturCook | Heavy capitals against small lowercase; the mark looked lumpy |
| Grenze Gotisch | Cleaner and more modern than Old English |

Both UnifrakturMaguntia and Pirata One are **SIL Open Font License 1.1** — see
`OFL-UnifrakturMaguntia.txt` and `OFL.txt`, which permit redistribution and
embedding. Sources:
https://github.com/google/fonts/tree/main/ofl/unifrakturmaguntia
https://github.com/google/fonts/tree/main/ofl/pirataone

## Using Engravers' Old English BT

That face is Bitstream/Monotype's and is **not in this repository**, because shipping
a commercial font without a licence is not something this project does.

The renderer is wired for it. Buy the licence, then drop the file into this folder
under any of these names and rebuild - no code change:

```
src/paperd/render/fonts/EngraversOldEnglishBT-Regular.ttf
src/paperd/render/fonts/EngraversOldEnglishBT.ttf
src/paperd/render/fonts/EngraversOldEnglishBT-Regular.otf
```

The chain puts UnifrakturMaguntia first; moving the three Engravers entries above it
is the whole change once a licence is in hand. Until then it falls through to Pirata
One,
so `paperd render` reports `masthead -> EngraversOldEnglishBT` the moment the file is
there. `.otf` works as well as `.ttf`.

A note on scope: a single-user print licence covers a print run. Using it inside a
public repository is a different grant, and the OFL stand-in is what keeps the code
redistributable without one.
