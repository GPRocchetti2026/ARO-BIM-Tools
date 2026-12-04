# ARO BIM Tools for Revit (pyRevit extension)

19 pyRevit buttons for everyday Revit production work: dimensions and tags, renovation phases, sheets and title blocks, schedules, model audit, families, and CAD-to-model / model export.

It is the same toolbar I use on my own projects as a remote Revit / BIM architect. It installs as a pyRevit extension and shows up as a **BIM** tab in the Revit ribbon.

- **Author:** Guillermo Rocchetti, licensed architect, Buenos Aires
- **Website:** [arquitecturareal.online](https://arquitecturareal.online/)
- **Download page (ZIP + description of every button):** [arquitecturareal.online/en/downloads](https://arquitecturareal.online/en/downloads)

## Requirements

- Autodesk Revit with [pyRevit](https://pyrevitlabs.io) installed.
- Developed and tested in Revit 2026 with pyRevit 6.1.
- Button names and tooltips are in English and Spanish (they follow Revit's language); some dialogs and reports are in Spanish.

## Install

1. Download this repository (**Code › Download ZIP**) or clone it into a permanent folder, for example `C:\pyRevit-Extensions\`. That folder must contain `ARO-BIM-Tools.extension`.
2. In Revit: **pyRevit tab › Settings › Custom Extension Directories › Add folder**, select `C:\pyRevit-Extensions\` and click **Save Settings and Reload**.
3. A new **BIM** tab appears in the ribbon.

### Before you use it

- **Drawn / Checked:** edit the initials in `BIM.tab/Planos.panel/DibujadoRevisado.pushbutton/script.py` (`DRAWN_BY` / `CHECKED_BY`).
- **Project Info** (US projects): applicable codes and zoning GIS sources are read from `lib/project_info_fuentes.json`. Replace the example entry with your own jurisdictions.
- Try every tool on a copy of your model first. Almost every action can be undone with a single Ctrl+Z.

## The buttons

### From CAD to the model, and from the model out
| Button | What it does |
|---|---|
| Boundary from CAD | Click inside a closed area of an imported DWG and it creates the floor, ceiling or filled region, with column and shaft openings already cut out. |
| Import Consultant | Reads each sheet number and name from a consultant's PDF and loads them into the sheet list, after showing you a table to review. |
| Export Model | Exports a data file with levels, rooms, walls, openings, fixtures and shafts, keeping existing and new work separate. |

### Dimensions and tags
| Button | What it does |
|---|---|
| Dimension Spaces | Adds the clear dimensions of every room, finished face to finished face, in both directions. |
| Dimension Walls | Dimensions the length of the selected walls and, optionally, door and window openings as a chain, with the overall dimension outside. |
| Tag New Walls | Tags only the walls that are new in the view's phase and skips those already tagged. |

### Renovation: existing, demolition and new
Tools for phase work in renovations of existing buildings. More about how I model and document renovations in Revit: [BIM for Renovation](https://arquitecturareal.online/bim-renovation).

| Button | What it does |
|---|---|
| Select Demolished | Selects everything set to be demolished in the view's phase, in the view or in the whole model. |
| Restore Demolished | Turns those elements back into existing to remain, in a single undo step. |
| Flip Layers | Reverses the layer order of a wall type, on the same type or on a copy. |

### Sheets and title blocks
| Button | What it does |
|---|---|
| Project Info | Fills in the project information block from the address: jurisdiction, zoning and applicable codes (US projects). |
| Date | Writes today's date, or a manual date, to every sheet and to the project information in one click. |
| Drawn / Checked | Fills in "drawn by" and "checked by" on every sheet at once, with the initials you set. |

### Schedules and drawing graphics
| Button | What it does |
|---|---|
| Fit Columns | Widens each schedule column to its longest text so no row wraps onto two lines. |
| Rebuild D/W Schedules | Replaces door and window schedules with standard ones, creates the missing parameters and places them back on their sheets. |
| Underlay Lines | On every plan with an underlay, shows what lies beneath as thin, grey, dashed lines. |

### Model audit and families
| Button | What it does |
|---|---|
| Element Diagnostics | Lists everything that changes an element's appearance or geometry and compares two elements that should be identical. |
| Clean View | Resets one or several views: no template, filters, graphic overrides or hidden elements, in a single undo step. |
| Replace Fixtures | Swaps families to a different host type (e.g. from ceiling-hosted to face-based) keeping location, rotation and parameters. |
| Beam Grid | Generates a parametric ceiling beam family, flexes it with several sizes, checks every beam and saves it ready to use. |

## License

MIT: free to use and modify in your own work, provided "as is", without warranty of any kind. See [LICENSE](LICENSE).

Questions or feedback: guillermo@arquitecturareal.online

---

**ES:** Barra de herramientas pyRevit con 19 botones para producción en Revit. Instalación: descargar o clonar en una carpeta fija (por ejemplo `C:\pyRevit-Extensions\`) y en Revit: pestaña pyRevit › Settings › Custom Extension Directories › agregar la carpeta › "Save Settings and Reload". Aparece la pestaña "BIM". Editar las iniciales del botón "Drawn / Checked" en su `script.py` antes de usarlo. Uso libre, sin garantía. Más información en [arquitecturareal.online/descargas](https://arquitecturareal.online/descargas).
