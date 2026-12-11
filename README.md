# Rita's Rewind modding

Download **RitasRewindModding.exe** from the latest GitHub release and put it in its own folder. Run it and choose the Steam folder that contains `MMPR_RR.exe`. The first launch reads `assets.pie` from that install and keeps a local copy beside the program. **Content Editor** edits stages, characters, and the rest of the game files. **Mod Manager** imports mod ZIPs, turns mods on or off, and plays the ones you enable. Your mods are stored in a `mods` folder next to the program. Custom Rangers, enemies, and bosses need Steam build **17373349**.

Double-click **Play Rooftop Remix.cmd** with Steam running and the game closed. It builds the sample and launches the local playtest copy. In English, the new-game menu entry reads **MOD GAME**. Start a new local run and reach Downtown Rooftops. The sample adds a three-Tenga follow-up phase to the first fight in that stage.

## Play community mods together

Open **Open Mod Manager.cmd** and use **Import package...** to install shared ZIPs. Mods start enabled. Click the checkbox next to any mod to exclude it from the next launch. **Play Enabled Mods** loads every checked mod in one playtest.

Go to **Bonus Modes → Custom Stages** in the game. Select a stage, then choose a Ranger from the stock and custom roster. The custom stage picker is for solo play.

Different versions of a brawler stage get separate menu entries. If mods replace the same shared asset or story route, the later mod in the manager's alphabetical list takes priority for that overlap. The combined session supports up to eight custom Rangers, eight custom enemies, and 32 custom stages.

## Content editor

Double-click **Open Content Editor.cmd**. It opens Rooftop Remix on its extra Tenga phase. Select a level, then pick a wave, phase, or enemy in the tree. The map shows the selected wave's spawn coordinates and trigger line. To move an enemy, edit its coordinates, drag it on the preview, or use the arrow keys (hold Shift to move by 10). **Place on map** still sets the ground position with one click. **Find** filters the encounter list. **Duplicate** copies the selected wave, phase, or enemy, and **Move up** / **Move down** reorder it. **Face left** and **Spawn** are on the enemy form. Use **Add enemy** to choose a spawn type and phase. Other enemy values stay in **Level JSON**. The **Edit** menu on the preview switches from enemies to **Props** or **Collision**. Props can be added, duplicated, and dragged, and the outline is the prop’s ground footprint. Collision edits the walkable edge and the holes: drag a point, a corner, or a hole’s center. The depth shown as Z is stored as Y on those points.

Choose **New mod** to work from stock data in a separate mod folder. **Save** writes the level to that mod. **Build** produces **playtest/assets.pie**. **Build & Play** builds and launches the local playtest copy after you close the game. The editor covers combat waves and spawn positions in the JSON levels. **Level JSON** opens every other value in that stage, including backgrounds, collision, props, and scripts. **Cutscene** opens that level's conversation as a preview you can edit.

The **Stage preview** draws enemy sprites from the selected phase over the stage art. Selecting a whole wave shows all its phases. Click an enemy sprite or its marker to select the spawn. Player starts use P1–P6 labels and representative Ranger or teen sprites. Imported skins appear in the preview for the active mod. Use the **Sprites** checkbox to switch back to markers. **Wave view** follows the selected encounter. **Whole stage** keeps the artwork in proportion. Drag the horizontal scrollbar or use the mouse wheel over the preview to pan. Selecting a wave brings it into view. **Coordinates only** hides the artwork. The dotted stem under an airborne spawn shows its ground position. **Place on map** sets the ground X and Z, and the Y field controls height. The preview composites static scenery and uses an approximate parallax camera. Animated effects and moving props are visible during playtests.

### Create a custom Ranger or enemy

1. Pick your mod and open **Characters**. In **New Ranger**, choose **Copy moves from** and select one of the six stock Rangers. The choice supplies the new slot's gameplay moves and animation templates. **New Enemy** copies the Time Putty move set and its animation templates. **New Boss** copies Goldar's fight and his animation templates.
2. In **Frame-by-frame**, use **Export PNG templates**, edit the frames at their original size, then choose the same folder with **Import PNG frames**. To change one frame, select it and use **Replace selected PNG**. Unprovided frames keep the existing or donor artwork. **Quick poses** is the shorter path for either role: import a transparent, right-facing Idle PNG and optional pose tiles or a 3 × 3 pose sheet. Empty poses use Idle.
3. For an enemy or boss, pick a wave and phase under **Add to stage**, or select **Create without a spawn**. You can also place it later from **Add enemy** in the stage editor.
4. Choose **Create Ranger**, **Create Enemy**, or **Create Boss**, then use **Build & Play**. Custom Rangers appear after the original Rangers in the solo chooser. Use the normal left and right controls to move through the whole portrait strip. Custom enemies and bosses appear in the stage tree and sprite preview under their display names.

| Row | Left | Middle | Right |
| --- | --- | --- | --- |
| 1 | Idle | Step 1 | Step 2 |
| 2 | Quick attack | Wide attack | Airborne |
| 3 | Guard | Hit reaction | Knocked down |

Each mod can hold up to eight custom Rangers, eight custom enemies, and eight custom bosses. **New Ranger**, **New Enemy**, and **New Boss** default to the next free slot. Choose an **Edit** entry in the slot picker to update an existing character's artwork. Earlier custom Rangers use Red's moves. Custom enemies use Time Putty AI and can share a wave. Custom bosses use Goldar's fight and their own frames. Each slot has its own artwork and animations. The extra slots use the Steam build **17373349** native patch.

Use **Use an existing slot** to reskin a familiar Ranger or enemy. For frame-by-frame edits, select the character under **Frame-by-frame editing** in **Characters**. **Export templates** saves its named PNG frames. Keep the original filenames, dimensions, and transparency, then select **Import PNG frames**. To regenerate a custom Ranger's portrait or menu name, select its **Edit** entry in **New Ranger** and import its artwork. To replace a custom enemy's or boss's frames, select its **Edit** entry in **New Enemy** or **New Boss**.


### Game assets

Open **Game assets** to browse or search the full archive. The filters include stages, Rangers, enemies, bosses, Zords, sprites, props, audio and video. Select a JSON file to edit any field, list, or value. A cutscene opens in **Preview**: the step list, portraits, titles, and the line. Edit the line, who is speaking, and the delay, then **Save**. A `str_` value is shown as its English line. Change that sentence to use your own line. An animation opens on its frames: export or replace a PNG at the same size, then **Save** writes the sprite bank. `strings/locale.strings` opens the English line list. A font shows its sheet, and the credits text opens for editing. A `.waves` bank lists its sounds. Select one and press **Play**. **Fields** and **Source** are still there for JSON. **Source** shows the raw text, and Lua files open there too. Use **Export file**, **Import file**, or **Duplicate** for other formats such as models, sprite banks, and audio packs. All changes go into the active mod.

- **Add PNG sprite** registers your PNG under a new name in the sprite bank you choose. Paste that name into a background, prop, or animation that uses that bank. For a brawler stage preview, choose **sprites/brawler.sprite** and reference the name in the level JSON's background sprites.
- **New stage** copies a layout template to a new stage file and opens it in the visual editor. Edit the full JSON in **Game assets** and use the visual editor to place enemies.
- **Use stage in slot** binds a stage to an existing gameplay route. Each build takes the latest saved version of the stage. Select the existing entry marked **Route** and choose **Clear stage slot** to restore the mod's original routing.
- **Rangers, enemies, bosses, and Zords** can be edited through their existing animations, sprites, scripts, and model assets. The **Characters** panel offers frame templates for existing 2D gameplay slots.

The native demos use executable patches for an extra Ranger and an extra enemy. Additional story-map entries require engine work. New archive files need a reference from content the game loads.

### Time Putty enemy template

The optional **Enable extra enemy slot** checkbox in **Characters** makes **Custom Enemy** available with the built-in Time Putty artwork. **New Enemy** enables the slot automatically and supplies custom artwork. The separate **Play Native Enemy Demo.cmd** launcher places the template in the first Canyon Path encounter.

### Signal Ranger playtest

Double-click **Play Native Ranger Demo.cmd** with the game closed. Start or continue a solo game, then use the normal left and right controls on **Choose Your Ranger**. **Signal** sits at the far right of the portrait strip. Move the highlight to see a large preview, then confirm with the usual control. Green is available in this playtest from the start, including on a fresh save.

Signal uses separate brawler art and animations and shares Red's moves and stats. The native patch and new selection screen apply to the local playtest for Steam build **17373349**. The normal multiplayer chooser uses the original roster. Run `python ranger_lineup_art.py` to rebuild the solo preview art.


## Edit the sample by hand

Open **mods/rooftop-remix/files/levels/level_rooftops.json**. The added enemies are in the first wave's third phase, at **waves[0].phases[2].enemies**. Each enemy has an **enemy_type** and **x**, **y**, and **z** coordinates. Save your edits, close the playtest, and double-click the launcher again.

The sample also changes **strings/locale.strings** to show the English menu marker. The level JSON can be built on its own.

## Start another mod

Open PowerShell in this folder. The tools use the Python already installed on this PC.

    python modding.py list levels/
    python modding.py extract my-mod levels/level_tutorial.json
    python modding.py build my-mod
    python modding.py play my-mod

- **list** searches the base archive for paths. Try **anims/**, **props/**, **stream/** or **levels/**.
- **extract** copies a named original file to **mods/my-mod/files/**. It stops if the destination already exists, so you can edit the copy.
- **build** writes **playtest/assets.pie**. To add or replace a file, place it in your mod's **files** folder at its exact archive path. New files need a reference from data that the game loads.
- **play** builds and starts the local test copy. Use the standard Steam Play button for the base game.

The **archive** folder holds a local backup of your Steam asset package and its editable ZIP form. The baseline comes from Steam build **17373349**. **game-path.txt** points to the Steam install. The conversion tool is [Cowabunga 1.0.7](https://github.com/Masquerade64/Cowabunga/releases/tag/Release10.7).

