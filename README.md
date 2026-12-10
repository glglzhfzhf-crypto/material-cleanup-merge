# Material Cleanup & Merge

Version 1.0.0 · Blender 5.3+


**A Blender add-on to merge duplicate materials, remove unused slots and batch rename across all scenes.**

Imported a model or duplicated a scene and ended up with `Material.001`, `Material.002` or more? Clean up the entire .blend from one sidebar, whether it is a product model, an architectural scene or an asset library. For industrial design, Auto Rename uses name and shader clues to organize materials by family and finish.

![Desk Dial demo: 10 materials became 7 and three unused slots were cleared](media/Material_Cleanup_Workflow.png)

*Desk Dial smoke test, Blender 5.3: two scenes scanned, three numbered copies merged, three unused slots removed. Selected rows shown.*

**Requires Blender 5.3 or later.** Open the 3D View sidebar with **N**, select **Material Cleanup**, and press **Scan Materials**. For ZIP installation: **Preferences → Add-ons → Install from Disk**, then select the original ZIP. Restart Blender if switching editions or replacing an older install.

- **Find in Scenes:** scan the entire file and locate materials used in other scenes.
- **Replace with Active:** check source materials, click the replacement, then apply.
- **Merge Numbered:** consolidate names such as `Plastic - Satin.001`. It is a name-based operation; check that the materials are intended to match.
- **Clean Unused Slots:** remove mesh material slots with no face assignment. Linked and modifier-dependent slots are left alone when cleanup cannot be verified.
- **Auto Rename:** suggest consistent CMF names from name and shader evidence. It does not edit shaders.
- **Clipboard review:** optionally copy neutral evidence for review outside Blender and paste back JSON suggestions. Review and apply them explicitly.

Cleanup and deletion change the current .blend. Test on a copy, check the result, then save manually. The add-on does not save your file automatically.

Optional direct AI review requires a personal OpenAI API key and separate API billing. The add-on honors Blender’s Allow Online Access preference. It sends only the displayed evidence after you press **Send to OpenAI**, not raw material names, files or images.

Try the [Desk Dial sample](examples/Desk_Dial_CMF_Demo.blend) and see the [original render](media/Desk_Dial_Hero.png) before running bulk cleanup on a production file. Download the installable ZIP from this repository’s Releases page, not GitHub’s source archive.

[한국어 안내](README_KO.md)

## AI-assisted material naming (optional)

AI Review summarizes shader-node evidence such as roughness, metallic, transmission, coat, bump and normal maps, plus generalized usage clues when available. It suggests a material family, finish and feature, for example `Plastic - Satin - Bump`, with a reason. Review the suggestions before applying them individually or in bulk. This changes names and categories, not shader nodes, and does not identify exact manufacturing grades. If the evidence is unclear, keep the existing name.

- **Direct OpenAI review (GitHub edition):** enable Blender's online access, set your own OpenAI API key, and click **Send to OpenAI**. API billing is separate from ChatGPT. The request sends summarized evidence, not your .blend file, images, raw material names or file paths.
- **Manual review without an API key:** copy the review prompt to your chat, then paste the returned JSON into Blender. Core cleanup and local Auto Rename run without AI or an API key.

License: GNU GPL v3 or later. See LICENSE.
