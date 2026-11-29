{
  description = "Wruh fresh handler extraction environment";

  inputs = {
    equanimity = {
      url = "github:heartpunk/equanimity/d0d69a4823c5a8acace7776403ba033301354809";
      flake = false;
    };
    stock-declarations = {
      url = "github:heartpunk/equanimity/b3bf5c225390a125e20a5a9c7067e7798fc424a9";
      flake = false;
    };
    analysis-nixpkgs.url = "github:NixOS/nixpkgs/0dc498bfe49baeb18b0f9891e800b53bb2603193";
    ifrl.url = "github:heartpunk/ifrl/main";
    ayxg = {
      url = "github:heartpunk/ayxg/main";
      inputs.ifrl.follows = "ifrl";
    };
    nixpkgs.follows = "ifrl/nixpkgs";
  };

  outputs = { nixpkgs, ifrl, ayxg, equanimity, stock-declarations, analysis-nixpkgs, ... }:
    let
      systems = [ "aarch64-darwin" "x86_64-linux" ];
      ciPackages = nixpkgs.lib.genAttrs [ "x86_64-linux" ] (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          withSymbols = package: package.overrideAttrs (_: {
            dontStrip = true;
            stripAllList = [];
            stripDebugList = [];
          });
        in rec {
          stockLua = let
            stock = import "${stock-declarations}/stock/inputs.nix" analysis-nixpkgs.legacyPackages.${system};
          in pkgs.runCommand "wruh-stock-lua" {} ''
            mkdir -p "$out"
            cp "${stock.lua.output}/${stock.lua.files.elf}" "$out/lua.elf"
          '';
          apacheHttpdPinned = withSymbols pkgs.apacheHttpd;
          buildbuddyWorkerImage = pkgs.dockerTools.buildLayeredImage {
            name = "wruh-buildbuddy-worker";
            tag = "runtime";
            # Keep both absolute store paths used by the extraction actions.
            contents = [
              ifrl.packages.${system}.angr-python
              pkgs.stdenv.cc.cc.lib
              pkgs.bash
              pkgs.coreutils
              # The executor runs as UID 0 without USER or LOGNAME.
              pkgs.dockerTools.fakeNss
            ];
            extraCommands = ''
              mkdir -p usr/bin bin tmp
              chmod 1777 tmp
              ln -s ${pkgs.coreutils}/bin/env usr/bin/env
              ln -sfn bash bin/sh
            '';
            config = {
              Env = [ "PATH=/bin:/usr/bin" ];
              Cmd = [ "/bin/bash" ];
              Labels."org.opencontainers.image.source" = "https://github.com/heartpunk/wruh";
            };
          };
          publishBuildbuddyWorker = let
            # Trust only the local archive produced by the package above.
            policy = pkgs.writeText "wruh-worker-copy-policy.json" (builtins.toJSON {
              default = [ { type = "reject"; } ];
              transports.docker-archive."" = [ { type = "insecureAcceptAnything"; } ];
            });
          in pkgs.writeShellApplication {
            name = "publish-buildbuddy-worker";
            runtimeInputs = [ pkgs.coreutils pkgs.skopeo ];
            text = ''
              if (( $# > 2 )); then
                echo 'usage: publish-buildbuddy-worker [GHCR_REPOSITORY [TAG]]' >&2
                exit 2
              fi
              repository="''${1:-ghcr.io/heartpunk/wruh-dev}"
              if [[ ! "$repository" =~ ^ghcr\.io/[a-z0-9._-]+(/[a-z0-9._-]+)+$ ]]; then
                echo 'expected a GHCR repository without a tag or digest' >&2
                exit 2
              fi
              archive=${buildbuddyWorkerImage}
              tag="''${2:-buildbuddy-nix-$(basename "$archive" | cut -d- -f1)}"
              if [[ ! "$tag" =~ ^[a-zA-Z0-9_][a-zA-Z0-9._-]{0,127}$ ]]; then
                echo 'invalid image tag' >&2
                exit 2
              fi
              scratch=$(mktemp -d)
              trap 'rm -rf "$scratch"' EXIT
              digest_file="$scratch/digest"
              if [[ -n "''${GHCR_TOKEN:-}" ]]; then
                : "''${GHCR_USERNAME:?GHCR_USERNAME is required with GHCR_TOKEN}"
                export REGISTRY_AUTH_FILE="$scratch/auth.json"
                printf '%s' "$GHCR_TOKEN" | skopeo login --username "$GHCR_USERNAME" --password-stdin ghcr.io >&2
                unset GHCR_TOKEN
              fi
              skopeo --policy ${policy} copy --format v2s2 --digestfile "$digest_file" \
                "docker-archive:$archive" "docker://$repository:$tag" >&2
              digest=$(cat "$digest_file")
              if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
                echo 'registry did not return an image digest' >&2
                exit 1
              fi
              printf '%s@%s\n' "$repository" "$digest"
            '';
          };
        });
    in {
      packages = ciPackages;
      devShells = nixpkgs.lib.genAttrs systems (system:
        let pkgs = nixpkgs.legacyPackages.${system};
        in {
        default = pkgs.mkShell {
          inputsFrom = [ ifrl.devShells.${system}.default ayxg.devShells.${system}.default ];
          packages = [
            ifrl.packages.${system}.angr-python
            pkgs.git
            pkgs.jdk21_headless
            (if pkgs.stdenv.isLinux then pkgs.bazel_9 else pkgs.bazelisk)
          ];
          IFRL_ANGR_ENVIRONMENT = "${ifrl.packages.${system}.angr-python}";
          GHOT_NIX_ANGR_ROOT = "${ifrl.packages.${system}.angr-python}";
          WRUH_AYXG_SOURCE = "${ayxg.outPath}";
          WRUH_EQUANIMITY_SOURCE = "${equanimity}";
          WRUH_ASPECTLIB_PATH = pkgs.python312.pkgs.makePythonPath [ pkgs.python312Packages.aspectlib ];
          JAVA_HOME = pkgs.jdk21_headless.home;
          GHOT_NIX_LIBSTDCXX_ROOT = pkgs.lib.optionalString pkgs.stdenv.isLinux "${pkgs.stdenv.cc.cc.lib}";
          GHOT_REAPI_WORKER_RUNTIME_ROOT = pkgs.lib.optionalString pkgs.stdenv.isLinux "/nix/store/v1g3lwbbarxyrdl4b6b2mgdgdx9b7v9q-ghot-reapi-worker-runtime";
          shellHook = ''
            # Use IFRL's shared Python environment after inherited hooks run.
            export PATH="${ifrl.packages.${system}.angr-python}/bin:$PATH"
            export PYTHONPATH="$PWD:${equanimity}:${ayxg.outPath}/python:$WRUH_ASPECTLIB_PATH''${PYTHONPATH:+:$PYTHONPATH}"
          '' + pkgs.lib.optionalString pkgs.stdenv.isLinux ''
            # Keep the runtime available without shadowing the shared Lean toolchain.
            export PATH="$PATH:/nix/store/v1g3lwbbarxyrdl4b6b2mgdgdx9b7v9q-ghot-reapi-worker-runtime/bin"
          '';
          PYTHONNOUSERSITE = "1";
          PYTHONSAFEPATH = "1";
        };
        });
    };
}
