# Roller families: batch generation, naming and storage

The Texture Roller tab is now a family workspace. A family can include any of Standard, Mini and Extended, each with its own PNG and settings. Choose Solid F, Hole H, or both for each included size. One Generate action submits the entire batch and saves the result. Cookie Cutter remains available separately.

Each selected size/body now generates **two relief versions** in the same revision folder: `A00001-SF_original-name_embossed.stl` and `A00001-SF_original-name_debossed.stl`. Here Embossed means a raised clay impression made by a recessed roller; Debossed means a recessed clay impression made by a raised pattern on the roller. Debossed complements the depth map within the same outer diameter. Both use the same depth, length, bore and crop. The two PNG inputs are identical; their JSON records opposite `invert` values, and the final STL geometry differs. Older saved single-relief revisions remain accessible.

### Manual seam inspection

After an image is loaded, Inspect wrap seam displays approximately 15% of the full periodic map width, with the last 7.5% on the left and the first 7.5% on the right. The dashed centre line is the final wrap join. Scroll vertically inside the strip to inspect the whole length.

Drag the artwork horizontally, use the Crop position slider, or focus the strip and use arrow keys to move the crop window inside the original doubled image. Dragging moves the artwork with the pointer; the crop window moves oppositely. The crop spans half the source width and remains entirely inside it. Position 0 is the leftmost window, 50% is centred and 100% is the rightmost window. Centre crop resets to 50%. The per-size position is saved and restored; old projects default to the centre. Replacing an image resets its crop position.

During movement, the immediate browser preview is approximate. Wait for **Exact crop preview** to make the final visual check: this uses the same grayscale conversion, integer crop box and Lanczos resizing as generation. Mirror tiling, if enabled, is included in the inspected periodic map. Mesh smoothing is applied later, so inspect the STL as well. The strip does not automatically repair a damaged join or certify seamlessness. With cropping disabled it remains an inspection-only view.

| Size | Code | Length × diameter | Artwork width × height |
| --- | --- | --- | --- |
| Standard | S | 100 × 40 mm | 1257 × 1000 px |
| Mini | M | 70 × 25 mm | 785 × 700 px |
| Extended | E | 150 × 30 mm | 942 × 1500 px |

## Naming convention

`A00001-SH_original-name.stl`

- A: one chosen uppercase letter identifying the roller line. Give it a label such as Botanical, Christmas or Geometric. Letters are user-assigned; no category mapping is imposed. A is the initial selection. Once named, a line keeps that category across its saved families; use another letter for another line.
- 00001: exactly five digits, the family order number within that line. Leave Family number blank for automatic allocation, or enter an unused number from 1 to 99999.
- S / M / E: Standard / Mini / Extended.
- H / F: through-hole / full solid body. The actual hole diameter is stored in settings; H alone does not encode it.
- Original name: the uploaded filename stem, with unsupported filename punctuation converted to underscores. Existing family prefixes are removed before applying the current one; very long stems are shortened.

Examples for one family: `A00001-SF_roses.png`, `A00001-SF_roses.stl`, `A00001-SH_roses.png`, `A00001-SH_roses.stl`, `A00001-MF_small-roses.stl`, `A00001-EH_tall-roses.stl`.

Each generated PNG/STL/settings-JSON triplet has the same stem. If both F and H are selected, both triplets include the same processed PNG. Coloured pixels are accepted automatically and converted to 8-bit grayscale luminance before any cropping, resizing or meshing. RGB, RGBA and indexed inputs are supported; grayscale values remain unchanged, and alpha below 128 becomes white. No roller colour-tolerance threshold is required. The original upload is retained separately whenever normalization or cropping changes it; only an already-grayscale, opaque, uncropped upload is copied byte for byte into the output pair. Conversion counts and method are recorded in JSON, with an advisory when coloured pixels were converted. The app never invents a hole in the artwork. Rollers default to solid; H enables an editable 8 mm bore initially. Settings enforce the remaining wall below the deepest recess.

### Prepared double-width artwork (default)

Each size card has **Crop double-width artwork**, enabled initially. Prepare two copies along X, repair their central join outside ShapeHappens, then upload the double-width PNG. Input dimensions no longer need to match an exact pixel count. The app extracts the middle half of the image width, keeping the entire height, then resizes that crop to the preset PNG dimensions with Lanczos filtering. No mirroring or seam repair is performed.

| Size | Easy double-width ratio | Example input | Final output |
| --- | --- | --- | --- |
| Standard | 5:2 (2.5:1) | 2500 × 1000 px | 1257 × 1000 px |
| Mini | 9:4 (2.25:1) | 2250 × 1000 px | 785 × 700 px |
| Extended | 5:4 (1.25:1) | 1250 × 1000 px | 942 × 1500 px |

The output PNG in each PNG/STL pair is the processed image used for meshing. The original uploaded bytes are retained separately as a prefixed `*_input.png`, so reopening always starts from the original. Crop coordinates, input/output sizes, resampling, aspect-ratio adjustment and original/output hashes are recorded in JSON. Width and crop origin use integer floor for odd pixel counts. No vertical content is cropped.

Proportional up/down scaling is unrestricted within the normal input limits; unequal scaling of the two axes is limited to 5%. Precisely, distortion = max(target aspect / cropped aspect, cropped aspect / target aspect) - 1. The simple ratios above need approximately 0.56%, 0.32% and 0.48% adjustment respectively. The app reports resizing and the actual distortion in the saved model's advisories. Input must have at least 8 pixels per axis, at most 40 million decoded pixels, and fit the existing 12 MB upload limit. Source resolution still limits detail.

Turn the option off for an already finished single-width PNG; its bytes remain unchanged. Excessive aspect-ratio adjustment produces a clear error. Previously saved families without a crop setting reopen with it off. New families default to on, and the choice is saved per size and revision. Cropping does not certify artwork seamlessness: the prepared join remains the artist's responsibility.

## Saved folders

```text
ShapeHappens/
  roller-families/
    A/
      A00001/
        revisions/
          r001/
            family.json
            A00001-SF_roses.png
            A00001-SF_roses.stl
            A00001-SF_roses.json
            A00001-SH_roses.png
            A00001-SH_roses.stl
            A00001-SH_roses.json
            A00001-MF_small-roses.png
            A00001-MF_small-roses.stl
            A00001-MF_small-roses.json
          r002/
            ...
```

Revision numbers live in folders so your required filename prefix stays unchanged. `family.json` is an internal family index, not a roller asset: it records family identity, source filenames, per-size settings, selected variants, statistics and warnings. Each prefixed JSON records exact generation settings and SHA-256 hashes of the PNG and verified STL.

This is a separate folder inside the local repository checkout. Generated binary files are excluded from Git, as the earlier library was; they are not automatically uploaded to GitHub. Back up `roller-families/` to retain images, meshes and revision history on another device. Keep the full family folder intact. Existing `library/` single-roller archives are preserved; no line or family IDs are guessed for those older files.

## Reopen and adjust

1. Upload a separate PNG to each required size card. Uploading selects that card; uncheck a card to omit it.
2. Choose a line letter and line label, optionally a family number, and a title.
3. Set recess depth, quality, F/H variants and hole diameter per size. Advanced controls retain smoothing, minimum wall, inversion and mirror tiling. Colour defects are normalized automatically.
4. Generate & save family. Progress shows completed model count. The batch builds models sequentially in the background to bound geometry memory; a single click still creates the whole selected family.
5. Use Saved families to search by ID, title or line name. Opening a family restores its PNGs and settings from disk, without requiring re-upload.
6. Change settings or replace selected PNGs and Generate & save new revision. Previous revisions remain intact. The revision selector lets you inspect and download earlier outputs; open the latest revision before editing.
7. Each saved model has PNG, STL and Settings download links and a Preview button. Preview loads that exact saved STL, one model at a time.

All selected models must pass geometry and STL-reload validation before a new revision is published. A failure removes temporary batch files and preserves previous revisions. Failed new-family attempts can leave gaps in automatic numbering. The app prevents two active updates to the same family and rejects saving against a stale revision. Up to three batches can be queued; one is processed at a time. Use one local server process for this library.

The browser can resume following a batch after a refresh. Completed families remain retrievable after server restarts. If the server is interrupted during a batch, the last completed revision stays valid; an unpublished `.pending-*` directory may remain and is not shown as a saved family.

## Artwork instruction compatibility

Your depth-map instructions remain compatible with the physical presets: white is zero recess, black is maximum recess, X wraps, Y does not. Deliberate grayscale depth maps remain the authoring target, but occasional colour defects no longer block imports: the app normalizes them to grayscale. A valid mesh does not certify motif completeness, true depth semantics or a seamless composition. Keep inversion and mirror tiling off for compliant source artwork unless deliberately requested. PNG/STL pairs share the requested family prefix; manufacturing parameters and revisions are recorded in JSON and folders.

API: `POST /api/families/batch` accepts a JSON `config` multipart field and optional `standard`, `mini`, `extended` PNG uploads; it returns a job ID with HTTP 202. Poll `/api/families/jobs/{job_id}`. `GET /api/families` lists saved families; `GET /api/families/A00001` restores the latest revision, or use `?revision=1`. Saved files are served only when listed in that revision's manifest.

## Bulk maps with common settings

Open **Bulk create rollers** to select up to 50 maps (12 MB each, 256 MB total).
Choose a line, one size preset, and shared depth, quality, smoothing, minimum
wall, crop position, mirror tiling, body variants and relief options. Each map
gets its own automatically numbered family. Its title comes from the original
filename without the extension; source names still follow the family prefix
in generated asset names. Duplicate filenames get distinct family numbers.

Maps are processed sequentially. Every map is its own transaction: an invalid
map or geometry/storage error skips that map and continues with later maps.
The report lists each saved family or error. Successful PNG/STL/settings pairs
remain in the normal library and can be reopened individually to inspect seams,
change settings, add sizes or save another revision. A failed map publishes no
partial family. Both embossed and debossed versions are on by default.

Polling resumes after a browser refresh. After a server restart, completed
families remain saved; unfinished work must be submitted again. Upload staging
is temporary and removed when processing finishes. As with ordinary family
jobs, the progress report is in memory; saved family revisions are persistent.

API: `POST /api/families/bulk` accepts repeated `images` multipart uploads and a
JSON `config` containing `line`, `line_name` and one shared `item` using the
FamilyItem schema. Poll `/api/families/jobs/{job_id}`. `completed` counts maps;
`succeeded`, `failed` and `results` report per-map outcomes. A finished bulk job
has state `complete` even if individual maps were skipped; inspect `failed`.

## Recover failed bulk rollers

**Failed rollers to fix** is a persistent list, separate from the temporary
progress report. A failed map retains its source (when within the upload limit),
settings, original error and attempt history under
`roller-families/.bulk-recovery/<recovery-id>/`. This survives browser refreshes
and server restarts. Completed families are never regenerated by a retry.

Choose **Fix settings / replace PNG & retry** to restore that map's exact
settings into the editor. The error and suggested fix remain visible. Change
settings, inspect the seam/crop, optionally supply a corrected PNG, then retry
only this roller. You can also download the retained original. Replacement
sources are kept alongside earlier source versions. A repeated failure updates
the same recovery record and history; a success links the saved family and
removes the record from the unresolved list. Resolved records remain on disk.

Oversized uploads are not retained as truncated images; they keep the error and
settings and require a replacement within 12 MB. If disk space or permissions
prevent recovery storage, the report explicitly says so. Old bulk failures from
before this feature cannot recover uploads already discarded by the old build.
An interrupted retry becomes actionable again after a restart.

API: `GET /api/families/recovery` lists unresolved records;
`GET /api/families/recovery/{id}` restores a record; `/source` downloads its
retained map. `POST /api/families/recovery/{id}/retry` accepts optional JSON
`config` (same shared bulk schema) and optional `image` replacement, returns a
normal single-map bulk job (202), and rejects duplicate or already-resolved
retries (409). Errors include the actual generation/validation failure reason.

## Reserved line letters

Single-family generation, bulk creation and bulk recovery use the same line
selector and reservation data. Options include the letter and assigned type,
for example **C — Christmas · reserved**. Selecting a reserved letter shows
its canonical name in a read-only field; it cannot be reassigned to another
type. Unused letters show **Available** and require a name in the UI.

Existing family records supply reservations, so current letters and filenames
are preserved. Reservations persist through server restarts. A queued named
family temporarily reserves its letter too, preventing conflicting simultaneous
assignments. The first successful save establishes the permanent designation.
Both generation paths enforce this protection on the server.
`GET /api/families/lines` supplies all 26 letters with name and locked state.
