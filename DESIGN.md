# TaskMesh design

**Idea:** a TaskMesh job is a route map, so the interface is one. Tracks are steps, trains are pieces of work, and
signals are the places where a person decides. The map appears in the hero, the scroll story, the footer and the
live dashboard, and it always means the same thing.

**Colour has one meaning each**

| Token | Value | Meaning |
| --- | --- | --- |
| `--signal` | #FFC800 | A person's turn. Never decoration elsewhere. |
| `--ink` | #111111 | Tracks, type, footer |
| `--paper` | #FFFFFF | Reading surface |
| `--train` | #D42A12 | Work that is moving, and failures |
| `--clear` | #0B7A48 | Passed, signal clear |

**Type:** Archivo variable. Display is wide (118%) and heavy (780). Text is normal width. Monospace is only for code.

**Shape:** square plates with a 3px corner. Lines and space group things; boxes are for objects you act on.

**Motion:** 160ms for controls, 500-700ms for entrances, `power3.out`. Trains only move when work moves. With reduced
motion the final state is shown at once, with no smooth scrolling or pinning.

**Content rule:** every number, log line and code sample on the public pages comes from a real run or a cited source.
