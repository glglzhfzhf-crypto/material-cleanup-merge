# Material Cleanup & Merge

**A Blender add-on for merging duplicate materials, removing unused slots and batch renaming across all scenes.**

Imported a model or duplicated a scene and ended up with `Material.001`, `Material.002` and more? Clean up the whole .blend from one sidebar. It is built for product models, architectural scenes and asset libraries.

## What it does

- **Find in Scenes:** locate where a material is used across the entire file.
- **Merge Numbered:** consolidate `.001` and `.002` copies. Review them before merging, because matching names do not guarantee identical shaders.
- **Replace with Active:** swap checked materials for one chosen material.
- **Clean Unused Slots:** remove unassigned mesh slots while keeping the material datablocks.
- **Auto Rename:** standardize render names by material family and finish, for example `Plastic - Satin`. The add-on does not edit the shader.

## Requirements and installation

Blender 5.3 or later. Install the add-on ZIP from GitHub Releases, then open the 3D View sidebar with **N → CMF → Scan Materials**. Save a copy before bulk changes. GitHub source archives are not installable add-on ZIPs.

The private v1.9.0 install ZIP and original Desk Dial demo are being staged.
