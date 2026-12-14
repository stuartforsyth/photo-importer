# Dev shell for NixOS. Entered automatically by direnv (`use flake` in .envrc).
# See ~/code/nixos-dotfiles/docs/direnv-and-devshells.md
#
# The repo lives on the /data disk shared with Fedora, so .venv stays Fedora's
# (a venv built by one OS cannot run on the other). On NixOS the Python deps come
# from nixpkgs instead. The GTK4/libadwaita/libraw libraries are also what the
# planned Rust port (gtk4-rs + libadwaita) will link against.
{
  # Pinned to the revision this NixOS install runs (`nixos-version --revision`), not a
  # channel: a GTK app must use the same Mesa/Vulkan and fontconfig as the system, or
  # the GPU is not found. After a system upgrade, update this rev and `nix flake update`.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/4d32be5ef474bfdd57d7074c70e61e1f029b62af";

  outputs = { nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      python = pkgs.python3.withPackages (ps: with ps; [
        pygobject3 rawpy pillow exifread humanize pytest
      ]);
    in {
      devShells.${system}.default = pkgs.mkShell {
        nativeBuildInputs = with pkgs; [ pkg-config gobject-introspection wrapGAppsHook4 ];
        buildInputs = with pkgs; [ gtk4 libadwaita libraw ];
        packages = [ python pkgs.udisks ]; # udisksctl: SSD power-off
        # wrapGAppsHook only wraps built programs; a dev shell needs the GSettings
        # schemas and icon theme on XDG_DATA_DIRS itself.
        shellHook = ''
          export XDG_DATA_DIRS="${pkgs.gsettings-desktop-schemas}/share/gsettings-schemas/${pkgs.gsettings-desktop-schemas.name}:${pkgs.gtk4}/share/gsettings-schemas/${pkgs.gtk4.name}:${pkgs.adwaita-icon-theme}/share''${XDG_DATA_DIRS:+:$XDG_DATA_DIRS}"
        '';
      };
    };
}
