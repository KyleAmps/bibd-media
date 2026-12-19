"""Command-line entry point for project design checks."""

import argparse
import json
import sys

from bibd_media import __version__
from bibd_media.bibd import (
    DesignValidationError,
    load_block_design,
    validate_blocks,
    validate_parameters,
)


def _parser():
    parser = argparse.ArgumentParser(
        prog="bibd-media",
        description="Validate BIBD parameters and imported block designs.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    parameters = commands.add_parser(
        "check-parameters",
        help="check necessary BIBD parameter conditions (not existence)",
    )
    parameters.add_argument("--v", type=int, required=True)
    parameters.add_argument("--b", type=int, required=True)
    parameters.add_argument("--k", type=int, required=True)
    parameters.add_argument("--lambda", dest="lam", type=int, required=True)

    blocks = commands.add_parser(
        "validate-blocks", help="validate a JSON block list"
    )
    blocks.add_argument("json_file")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "check-parameters":
            r = validate_parameters(args.v, args.b, args.k, args.lam)
            result = {
                "parameters": {
                    "v": args.v, "b": args.b, "r": r, "k": args.k,
                    "lambda": args.lam,
                },
                "necessary_conditions_pass": True,
                "design_existence_proven": False,
            }
        else:
            v, k, lam, blocks = load_block_design(args.json_file)
            result = validate_blocks(v, k, lam, blocks)
        print(json.dumps(result, indent=2))
        return 0
    except (DesignValidationError, OSError, json.JSONDecodeError) as error:
        print("error: {}".format(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
