"""Render a portable R&D report with Python 3.10+; no third-party dependencies."""
import argparse
import json
import os
from pathlib import Path
import tempfile

from core import esc, evidence_anchor, para
from foresight_report import export_template, render_foresight
from legacy_v1 import ROLES, render_legacy, validate_legacy
from research_model import check_bundle, render_v2, validate_v2, write_bundle


def schema_version(data):
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int:
        raise ValueError('schema_version must be an integer from 1 to 4')
    return data['schema_version']


def validate(data):
    if schema_version(data) in (2, 3, 4):
        validate_v2(data)
    else:
        validate_legacy(data)


def render(data, *, bundle_mode=False):
    version = schema_version(data)
    if version == 4:
        validate_v2(data)
        return render_foresight(data, bundle_mode=bundle_mode)
    if version in (2, 3):
        return render_v2(data)
    return render_legacy(data)


def write_report(data, output):
    result=render(data, bundle_mode=False)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=output.parent,suffix='.tmp',delete=False) as handle:
            temporary=Path(handle.name);handle.write(result)
        os.replace(temporary,output)
    finally:
        if temporary is not None and temporary.exists():temporary.unlink()

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('data',type=Path,nargs='?')
    targets=parser.add_mutually_exclusive_group(required=True)
    targets.add_argument('--output',type=Path)
    targets.add_argument('--bundle',type=Path,help='Write report, reading catalog, CSV, data and hash manifest together (schemas 2–4).')
    targets.add_argument('--foresight-template',type=Path,metavar='NEW_DIR',help='Export the approved interactive workbook and blank Markdown without study data.')
    targets.add_argument('--diagnose-legacy',action='store_true',help='Diagnose old data without generating a ready report.')
    targets.add_argument('--check-bundle',type=Path,help='Check the generated manifest and every artifact hash.')
    args=parser.parse_args()
    try:
        if args.foresight_template:
            if args.data is not None: raise ValueError('The blank workbook takes no study data')
            export_template(args.foresight_template)
            print('Workbook exported:',args.foresight_template)
        elif args.check_bundle:
            check_bundle(args.check_bundle)
            print('Bundle integrity PASS (not semantic review)')
        else:
            if args.data is None: raise ValueError('An input data file is required')
            data=json.loads(args.data.read_text(encoding='utf-8-sig'))
            if not isinstance(data, dict): raise ValueError('Research input must be a JSON object')
            if args.diagnose_legacy:
                if schema_version(data) not in (1,2,3): raise ValueError('Historical diagnosis is only for schemas 1–3')
                validate(data)
                print('Historical structure checked. No new report or readiness claim.')
            elif args.bundle:
                write_bundle(data,args.bundle,render)
                print('Bundle generated:',args.bundle)
            else:
                write_report(data,args.output)
                print('Report generated:',args.output)
    except (ValueError,KeyError,TypeError,OSError) as error:parser.exit(1,'Report not generated: '+str(error)+'\n')
