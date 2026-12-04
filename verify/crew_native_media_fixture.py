"""Serve the exercised crew and its loopback media for manual screenshots."""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.test_crew_native_media_e2e import CrewNativeMediaTests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18967)
    args = parser.parse_args()
    case = CrewNativeMediaTests('test_reference_to_generated_image_in_member_detail')
    case.app_port = args.port
    # The stop file lets the caller trigger unittest's LIFO shutdown/DB cleanup.
    stop = Path(tempfile.gettempdir()) / f'crew-native-screenshot-{args.port}.stop'
    if stop.exists():
        raise SystemExit(f'Remove stale stop marker before restarting: {stop}')
    try:
        case.setUp()
        case.test_reference_to_generated_image_in_member_detail()
        page = case.request(f'/api/crews/{case.cid}/messages')
        source = next(m for m in page['messages'] if m['sender_id'] == 'artist' and m['run_id'])
        print(json.dumps({'url':case.base, 'crew':case.cid, 'member':'artist', 'conversation':case.conv,
                          'source_message':source['id'], 'run':source['run_id'], 'reference':str(case.ref),
                          'reference_bytes':case.ref.stat().st_size, 'jpeg_sha256':case.wire.expected_digest,
                          'output_bytes':len(case.wire.output), 'stop_file':str(stop)}, ensure_ascii=False), flush=True)
        while not stop.exists():
            time.sleep(.5)
    except KeyboardInterrupt:
        pass
    finally:
        case.doCleanups()
        stop.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
