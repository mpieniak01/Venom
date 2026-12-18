# Venom Avatar

[Polski](PL/AVATAR.md) · [Dashboard setup](DASHBOARD_GUIDE.md) · [Model source files](../data/avatar/source/README.md)

Choose **Avatar** below **Voice chat** in the sidebar or open `/avatar` on the running dashboard. Use the WebGL preview to rotate a model, test expressions, layer effects over materials and compare variants.

**Before experimenting**, select a model, open **Model library → Model archive** and choose **Save checkpoint**. You have one checkpoint per model. The library and archive belong to the current browser profile and application origin. Keep a separate copy of the source files outside the browser.

## First experiment with Tutankhamun

1. Select **Tutankhamun**. If only **Tripo 2** appears, use **Add models** and select `COi-dxl7ccOKYhCDBLQDr_model.fbx` from `data/avatar/source/`.
2. Under **Material**, select **Original** and set **Effect** to **No effect**. Check the gold and colored details of the mask. Drag to see the profile. **Reset camera** restores the framing.
3. Select **Overlay** mode and choose **Blue hologram** under **Effect**. Try **35%** strength to keep the texture visible. The default overlay strength is 75%.
4. Choose **Set source point**, click a cheek and select **Save point for this model**. Dragging rotates the model. **Finish selecting point** exits picking mode.
5. Adjust glow and pulse speed. Under **Effect library**, enter a name such as “Soft hologram” and choose **Save as a new effect**. Compare it with the original hologram in A/B mode.
6. To return to the previous appearance, close the comparison and choose **Restore checkpoint** in the archive. Keep the earlier checkpoint until the experiment is complete.

## Models and expressions

A new library contains one built-in model, **Tripo 2**. Use **Add models** to import multiple nonempty FBX, GLB, glTF or OBJ files up to **32 MiB each**. Each file must be self-contained. The loader does not collect separate MTL, BIN or image files. Import saves the file. Open the preview to verify that its geometry loads.

| Model | Identification | Front |
| --- | --- | --- |
| Tripo 2 | Built-in GLB with separated lips | +X |
| Mira | `wsPFyoAjIRq-bKeV3-TQq_model.fbx` | +X |
| Vega | `adybemkpPAqaw-QPMMZkV_model.fbx` | +X |
| Tutankhamun | `COi-dxl7ccOKYhCDBLQDr_model.fbx` with embedded textures | +X |
| Unprocessed Tripo | `venom-tripo-p2.fbx` | +X |
| Tripo OBJ | `KMqQUO_gguSnJfG9CmgzW_model.obj` without the original MTL | +Z |

Keep the FBX export filenames during import. The panel uses them to label Mira, Vega and Tutankhamun and to select the original material for the mask. You can rename an imported model in the library later (up to 64 characters). Other imports outside FBX default to +Z. Adjust **Model front axis** if the face points sideways.

**Idle** starts the prepared models with closed lips and open eyes. Switching or restoring a model stops the speech sample, exits comparison, resets expressions and restores the default front axis. Save effect edits before switching.

| Slider | 0% | 100% |
| --- | --- | --- |
| Jaw opening | Lips together | Maximum opening |
| Eyelid closure | Eyes open | Eyes closed |

A manual slider value, including 0%, overrides animation for that channel across state changes. **Automatic** releases both overrides. **Test speech with Piper (Polish)** plays a Polish sample using local Piper. The jaw follows the phoneme timings. Use **Lip animation comparison** to compare this with rhythmic movement on the same recording. Automatic blinking stops in **Idle** and **Offline**. The system preference for reduced motion disables automatic facial animation and pulse motion.

## HumanForge as an experimental source of faces

We are testing HumanForge as an additional way to generate natural faces with built-in facial expressions. In **Avatar → Face creator**, adjust the face parameters, skin, eyes and hair while viewing the 3D preview. Test the jaw and eyelids, enter a name, and choose **Save to library**. The browser creates a GLB with embedded textures and facial morphs, then opens the model in Studio with its original material. The model starts with its mouth closed and its eyes open. Studio separates HumanForge models from other library entries.

The **Visual effects** switch in the Studio preview temporarily hides the effects. Turning it back on restores the previous appearance.

## Avatar in conversations

In **Avatar → Studio → 3D preview**, use **Save for conversations** to publish the current model, orientation, material, eye and lip appearance, and effect settings and visibility to the Venom server. Classic chat, Chat 2.0 and Orb use the published profile across browsers and phones connected to the same Venom instance. Tripo 2 is the default until you save a profile.

Studio opens the conversation profile with its model, textures, camera angles, relative camera distance and slider values. Use the mouse wheel to zoom before saving. Background updates preserve the current draft. Without a published profile, Studio uses the local library.

You can try settings in the Studio preview before saving. **Reset camera** restores the default framing and keeps your edits. Reopen Studio to reload the published profile. The conversation profile also includes resting jaw and eyelid positions. During conversations, the chat state and audio playback drive the animation.

Set avatar availability independently for each screen in the frontend environment file, such as `.env.dev` for the local Venom stack.

```dotenv
NEXT_PUBLIC_CHAT_AVATAR_ENABLED=true
NEXT_PUBLIC_CHAT2_AVATAR_ENABLED=true
NEXT_PUBLIC_ORB_AVATAR_ENABLED=false
```

All three flags default to enabled. `CHAT` covers classic chat and the cockpit, `CHAT2` controls Chat 2.0 and `ORB` controls the Voice screen. Set a flag to `false` to detach the 3D scene from that screen. After changing a flag, restart the development frontend or rebuild the production frontend. Studio and the saved profile remain available.

The avatar opens in a floating window by default. Drag the model name bar to move it. The current browser tab remembers its position. The chevron collapses the preview and the close button hides the window. On desktop, Voice initially places the avatar below the sidebar navigation when space permits. After closing it, use **Show avatar** above **Settings**, or in the top bar on narrow screens. Classic chat and the cockpit use the same controls. In full screen, use the chat header instead. In Chat 2.0, use **Avatar** in the header or the face icon next to history on mobile. Wide screens also support docking the avatar beside the conversation.

### Conversation window performance

The conversation avatar targets 8 FPS at rest and 4 FPS after 15 seconds of inactivity. Blinks briefly raise the rate to 24 FPS. Camera interaction raises it to 30 FPS. The base rates are 12 FPS offline, 15 when thinking, in swarm mode or on error, 20 when listening and 30 when speaking. State changes bypass the limit for the first frame. Hidden tabs skip rendering. Collapsing or closing the window releases the 3D scene.

Conversation windows cap the pixel ratio at 1.25, use 12,000 samples for particle effects and simplify bloom. Studio on `/avatar` retains a pixel ratio up to 1.75, 18,000 samples and full bloom. Studio adjusts the frame rate to the animation and pauses rendering when the preview is static. Both views use the same geometry and facial animation.


### Earlier standalone trial

The initial experiments used a standalone generator. Their models were added locally in one browser profile. Import the saved files when starting with a new library.

1. The trial used [HumanForge 0.9.0, revision b629cbc](https://github.com/abdulrehman043/humanforge/tree/b629cbc9106f0565c909c4fa15cd91e5c98b38cf). Install dependencies in a local HumanForge checkout with `npm ci` and start the browser demo with `npm run demo`. The trial used a local `demo/venom-export.html` page and `demo/venom-export.ts` script in the HumanForge checkout.
2. Set the character's appearance using HumanForge parameters and prepare 1K textures. The shared trial script crops the bust at a plane between the neck and head bones, interpolates mesh data at the cut and preserves soft hair alpha. `exportHumanGLB` embeds the materials and textures. The local exporter skips vertex quantization and retains the `jawOpen`, `eyeBlinkLeft` and `eyeBlinkRight` channels.
3. In **Avatar → Model library → Add models**, select the GLB. Keep the **+Z** front axis, choose **Original**, and set **Effect → No effect** to inspect the base appearance. Keep the GLB and generator settings outside the browser for reimport or re-export.
4. Start in **Idle** and test each expression slider separately from 0% to 100% and back. Then choose overlays under **Effect settings → Effect** with the default source point. Check alignment around the eyes and lips, and test the expressions while an effect is active.

| Trial model | File |
| --- | --- |
| HumanForge – Naturalna twarz | `HumanForge - Naturalna twarz v3.glb` |
| HumanForge – Lena | `HumanForge - Lena.glb` |
| HumanForge – Marek | `HumanForge - Marek.glb` |

### Trial results

- **Expressions.** Jaw opening and closure of both eyelids worked on all three models. Lena and Marek use the shared export process without per-model expression profiles in Venom.
- **Surface overlays.** All eight effects were tested on the original material for Lena and Marek. Horizontal pulse, Vertical pulse, Silver dust and Eclipse looked correct without calibration. Both sliders were also tested together with Silver dust active.
- **Feature-aligned overlays.** Cybernetic mask, Blue hologram, Sapphire mesh and Supernova rendered on both models. Highlights sat too high above the eyes, and parts of the Blue hologram lines missed the lip contour. Alignment for these effects remains open.

## Materials and effects

Choose the base under **Material**. **Neural** can serve as a standalone metallic finish. **Add texture** accepts PNG, JPEG and WebP up to **12 MiB** and **4096 × 4096 px**.

Choose an effect and its **Effect mode** under **Effect settings**.

- **Overlay** keeps the base, framing, eyes and lips. At 0% strength only the base is visible, including in A/B comparisons.
- **Full styling** lets the effect take over the surface and framing. Turn **Visual effects** off to reveal the selected base.
- **No effect** keeps the assignment. Choose a custom effect color or reset it to automatic.

Profiles without `appearance.effectMode` retain their previous rendering. Choosing a new base in such a profile switches the preview to independent overlay mode while preserving whether the effect was enabled. Select **Save for conversations** to publish the result.

**Pearl** and **Copper** are full-face materials. Under **Skin tone**, choose **Marble**, **Malachite** or an uploaded texture. Expand the sections on the right to reach material, expression and effect controls.

**Natural** uses an adjustable skin tone and adds subtle skin detail. Changing skin tone preserves the effect state. Natural has its own eye and lip settings for each model, which the panel restores when you return to it.

Under **Eye and lip appearance**, choose **Unchanged**, **Color** or **Texture** separately for **Irises** and **Lips**. Set the intensity to suit the model's material. The panel remembers the previous color and uploaded image when you change modes. Both irises share one image. If a region cannot be identified on an imported model, its controls are disabled.

Under **Irises → Texture**, pick one of nine [MakeHuman textures](../web-next/public/avatar/irises/README.md). Each model remembers its selection. To switch back to your uploaded texture, click its filename below the presets.

Under **Lips → Texture**, choose **Natural rose**, **Peach** or **Warm brown** from the [built-in lip textures](../web-next/public/avatar/lips/README.md), or upload your own image.

Models with mapped eyelids remember their **Eye whites** setting. **Auto** preserves the previous shading for custom skin with active iris paint. **White** adds eye whites independently of the iris. **None** reveals the underlying material, which may already include white eyes.

| Effect in a new library | Visual characteristics |
| --- | --- |
| Horizontal pulse / Vertical pulse | Two wave directions with different gradation |
| Silver dust | Fine reflections and larger sparkling grains |
| Eclipse | Rim lighting along the profile and particles in shadow |
| Cybernetic mask | Cheek circuits and asymmetric eye lighting |
| Sapphire mesh | Rows of blue dots following the contours of the face |
| Supernova | Bright irises and a cluster of blue sparks |
| Blue hologram | Translucent grid with glowing temple, cheek and chin lines |

### What to save

| Scope | How it persists |
| --- | --- |
| Material, color, texture, effect mode, overlay visibility and strength | **Save model appearance** |
| Mode, color, texture and intensity for irises and lips | **Save model appearance**. **Restore original** clears both regions' custom settings, including the Natural variant. Restore a previously saved checkpoint to recover them |
| Effect color, pulse direction and gradation, particle density, glow and speed | **Save as a new effect** creates a shared variant with a name up to 70 characters and assigns it to the current model |
| Source point | **Save point for this model** stores a point for the model and effect pair. Saving a new effect also carries the point over to that variant on this model |
| Appearance before an experiment | **Save checkpoint** captures the name, appearance and one current effect with its source point |
| Pose, rotation, framing, front axis and unsaved effect edits | **Save for conversations** publishes rotation, front axis, resting jaw and eyelid positions and effect |

To move the source, enable the effect, exit comparison and select a state other than **Offline**. The point controls the part of the effect that depends on the source. In **Supernova**, moving it shifts the star field while the irises stay on the eyes. To remove the custom point, choose **Restore default source** and then **Save point for this model**.

**Compare effects A/B** requires two distinct saved effects. Animation starts paused. Use **Show A** and **Show B** to alternate between effects on the same model, material and overlay strength. Optionally select **Play animations**. **Assign A to model** or **Assign B to model** applies the visible variant. **Close comparison** keeps the previous assignment.

**Deleting an effect** removes its assignments and source points across all models in this library. The panel falls back to Horizontal pulse or the first available effect. An empty library keeps the base. Legacy neural profiles retain the clay fallback.

## Archive and recovery

Under **Model library → Model archive**, save a checkpoint after leaving A/B and saving effect edits or selecting a saved variant. Replacing the previous checkpoint requires confirmation. When upgrading an earlier library to version 8, the panel captures existing model settings as the first checkpoints. Save checkpoints manually for new models.

| Action | Result |
| --- | --- |
| Restore checkpoint | Restores the saved configuration. Adds the saved effect back to the library if missing |
| Restore original | Restores the source name and original material and clears the explicit effect assignment. Tripo 2 uses the current application GLB |
| Remove from library | Removes the active entry, assignment and model source points. Retains the file and previous checkpoint in the archive. Removal does not save current settings |
| Delete permanently | After confirmation, deletes the file and checkpoint of a removed import from browser storage. Unavailable for built-in Tripo 2 |

**Clearing site data also deletes the archive.** Check the profile, protocol, host and port before importing again. `localhost` and `127.0.0.1` have separate libraries. After data loss you can reimport the [retained sources](../data/avatar/source/README.md). The files do not contain the settings stored in the browser. Keep separate disk copies of new imports.

To inspect the historical slightly open lips, import `tripo-2-rest-gap.glb` separately and set +X manually. To rebuild the current Tripo 2 from the source FBX, install frontend dependencies and run `node data/avatar/source/create-open-mouth.mjs` from the repository root. **The generator overwrites** `web-next/public/avatar/venom-tripo-p2-open-mouth.glb`. Back up your working copy first.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Empty preview | Exit Offline, reset the view and verify WebGL support and file geometry |
| Missing mask colors | Select Original and No effect. Check for embedded FBX textures |
| Mouth or eyes do not move | Test the sliders manually and then select Automatic. A new export may need expression channels or a measured profile |
| Cannot save a checkpoint | Close A/B, save the point and variant or reselect a saved effect. Check for appearance errors and available browser storage |
| Library fails to open | Verify IndexedDB access. During an upgrade, close other dashboard tabs and reload |

## Developer reference

The [avatar components](../web-next/components/avatar/) run in the browser. `AvatarStudio` connects the libraries and state, `AvatarStage` initializes the Three.js scene, `avatar-model.ts` loads and normalizes meshes, and `avatar-scene.ts` controls materials, animation and effects. Chat 2.0 and Orb render the shared `ConversationAvatar` component with a profile published via `/api/v1/avatar/profile`. In conversations, the current audio level drives the jaw. The separate Studio sample supports Piper phoneme timing.

### Polish lip sync

The speech demo in Studio compares the rhythmic animation with local Piper, which uses phoneme timings to drive the jaw in sync with playback. Try both modes on Tripo 2, then repeat the comparison on a HumanForge face.

The backend looks for the voice at `models/avatar-piper/pl_PL-gosia-medium.onnx`. Use `AVATAR_PIPER_MODEL_PATH` to select another prepared Polish voice. Keep the ONNX file and its `.onnx.json` configuration in the same directory. Run these commands from the repository root with Piper 1.8 set up in the project Python environment. Model preparation uses ONNX in a temporary directory. The prepared voice runs without that package. [Polish Gosia voice model card](https://huggingface.co/rhasspy/piper-voices/blob/58a8b9408e89ae616f72cdef2df05ebce43aa58d/pl/pl_PL/gosia/medium/MODEL_CARD) · [Piper voice preparation](https://github.com/OHF-Voice/piper1-gpl/blob/v1.8.0/docs/ALIGNMENTS.md)

```bash
voice_dir=models/avatar-piper
voice=pl_PL-gosia-medium
source_url=https://huggingface.co/rhasspy/piper-voices/resolve/58a8b9408e89ae616f72cdef2df05ebce43aa58d/pl/pl_PL/gosia/medium
patch_dir=$(mktemp -d)
mkdir -p "$voice_dir"
curl -fLSs "$source_url/$voice.onnx" -o "$patch_dir/$voice.onnx"
curl -fLSs "$source_url/$voice.onnx.json" -o "$voice_dir/$voice.onnx.json"
.venv/bin/python -m pip install --target "$patch_dir/python" 'onnx==1.23.2'
PYTHONPATH="$patch_dir/python" .venv/bin/python -m piper.patch_voice_with_alignment \
  "$patch_dir/$voice.onnx" --output "$voice_dir/$voice.onnx"
```

### Same-page control

While `AvatarStudio` is mounted, call the method or dispatch an event on `window`. Run these examples separately to select the speaking state and return to idle.

```js
window.venomAvatar?.update({ state: "SPEAKING", jaw: null, blink: null })
```

```js
window.dispatchEvent(new CustomEvent("venom:avatar", {
  detail: { state: "IDLE", jaw: null, blink: null }
}))
```

States are `IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, `SWARM`, `ERROR` and `OFFLINE`. The `jaw` and `blink` fields use the 0–1 scale, so `jaw: 0.5` means 50%. Finite values are clamped to this range. `null` releases a channel to automatic control. Missing or invalid values leave the corresponding field unchanged. Setting `SPEAKING` alone leaves the automatic jaw closed and produces no sound. Play the Piper sample for synchronized mouth movement. Rhythmic motion is available in the lip comparison.

### Storage and extensions

- The [storage layer](../web-next/lib/avatar/model-library.ts) uses IndexedDB `venom-avatar-library` version 9. `models` holds active entries, `files` holds original imports, `model-archive` holds originals and checkpoints, `effects` stores presets, `effect-assignments` stores assignments and `effect-origins` stores points for model and effect pairs. `localStorage` stores `venom:avatar:active-model`. The ID `tripo-p2-open-mouth` preserves compatibility with earlier settings.
- **New models** should include `jawOpen` or `mouthOpen` and `eyeBlink` or separate left and right blink channels. `avatar-face-fit.ts` recognizes measured models by vertex count and aspect ratios. For new geometry, verify the front axis, eyes, chin and lip seam at 11 points. `avatar-face-rig.ts` separates the lips and adds eyelid motion at load time for compatible meshes without native expressions. It also corrects Tripo 2's eyelid closure at load time.
- **Color and texture placement** uses measurements from the resting mesh. For each eye, sample the inner edges of both lids at 21 positions spaced a quarter of an iris radius apart. When iris styling is active over a custom complexion, the exposed sclera uses a neutral shade. With **Auto**, the original material retains its own sclera. **White** adds eye whites over the original material. Sample the outer vermilion border of both lips at 21 positions from corner to corner. Check iris visibility and lip contours at 0%, 50% and 100% movement. The underlying material shows through the lips even at full intensity.
- **Mouth opening** follows the curved lip seam. The outer 9–18% of each half of the mouth stays in contact, depending on the model. Tripo 2 uses the same adjustment for the skin and the mouth lining at load time. Check the corners at 0%, 15%, 50% and 100% jaw opening.
- **Tripo 2 mouth width** is about 85% of the pupil spacing after loading. The viewer moves the corners inward after binding colours and textures to the vertices. The central lip shape at rest and the source files stay intact. The preview also reduces vertical jaw travel on the skin and mouth lining, tapering the opening near the corners. Regenerating the GLB from the FBX requires no manual narrowing.
- **New effects** belong in [effect-presets.ts](../web-next/lib/avatar/effect-presets.ts). For a new surface type, add a `*-surface.ts` shader, register it in `avatar-scene.ts` and integrate it with `avatar-sparks.ts` if needed. Account for the source point, overlay, face profile and blinking. Add a label in `avatar-effects.tsx` and [PL, EN and DE translations](../web-next/lib/i18n/locales/avatar/). To distribute the effect to existing libraries, add an IndexedDB migration in the next version that preserves previous user deletions.
- **Source picking** uses a raycast against the mesh in `avatar-source-picking.ts`. The point is stored in the model's rest coordinate system. When triangle indices and barycentric coordinates are available, the marker follows deformations.

### Verification after changes

Run the integrity check and component tests from the repository root.

```bash
(cd data/avatar/source && sha256sum -c SHA256SUMS)
(cd web-next && node --import tsx --test tests/avatar-state.test.ts tests/avatar-source-picking.test.ts)
```

In the panel, check front and profile views at 0%, 50% and 100% on both sliders. Inspect the lip corners, eyelid contours and eye lights. Save a source point and checkpoint, change the appearance, reload and restore the checkpoint. Also check A/B and remove and restore a test import.
