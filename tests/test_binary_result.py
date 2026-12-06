"""二进制图片只输出一次，并在统一清洗后验证字节完整性。"""

import asyncio
import base64
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import protocol
from OlivOSCockpit.config import Snapshot
from OlivOSCockpit.contracts import BinaryPayload, MAX_MEDIA_BYTES, Outcome


def image_outcome(raw=b'fixture image bytes'):
    digest = hashlib.sha256(raw).hexdigest()
    return Outcome({'image_id': 'fixture-image', 'data': base64.b64encode(raw).decode('ascii'),
                    'size': len(raw), 'sha256': digest, 'mime_type': 'image/png'},
                   binary=BinaryPayload(len(raw), digest, 'image/png'))


def encode(outcome, modern=True, **options):
    body = protocol.result_body(7, protocol.tool_result(outcome, ''), modern)
    return protocol.encode_reply(body, modern, binary=outcome.binary, **options)


class BinaryResultTests(unittest.TestCase):
    def test_tampered_payload_metadata_or_descriptor_fail_closed(self):
        for key, value in (('data', 'invalid'), ('size', True), ('size', 1),
                           ('sha256', '0' * 64), ('mime_type', 'image/svg+xml')):
            with self.subTest(key=key):
                outcome = image_outcome()
                outcome.data[key] = value
                reply = encode(outcome)
                self.assertTrue(reply.failed)
                result = json.loads(reply.body)['result']
                self.assertTrue(result['isError'])
                self.assertFalse(any(item['type'] == 'image' for item in result['content']))
        for binary in (object(), BinaryPayload(MAX_MEDIA_BYTES + 1, 'a' * 64, 'image/png')):
            outcome = image_outcome()
            outcome.binary = binary
            self.assertTrue(encode(outcome).failed)

    def test_field_redaction_never_returns_corrupt_image(self):
        for field in ('data', 'size', 'sha256', 'mime_type'):
            policy = Snapshot(redact_fields=(field,))
            reply = encode(image_outcome(), policy=policy)
            self.assertTrue(reply.failed, field)
            self.assertNotIn('"type":"image"', reply.body.decode())
        policy = Snapshot(redact_fields=('image_id',))
        reply = encode(image_outcome(), policy=policy)
        self.assertFalse(reply.failed)
        result = json.loads(reply.body)['result']
        self.assertEqual(result['structuredContent']['image_id'], '[REDACTED]')
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])

    def test_known_credential_replacement_in_base64_is_not_a_bypass(self):
        outcome = image_outcome()
        credential = outcome.data['data'][4:16]
        self.assertTrue(encode(outcome, known=(credential,)).failed)
        self.assertFalse(encode(outcome, known=(credential,),
                                policy=Snapshot(redaction_enabled=False)).failed)

    def test_cancelled_error_from_cleaning_propagates(self):
        with patch.object(protocol.redaction.Cleaner, 'value', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                encode(image_outcome())

    def test_error_outcome_cannot_emit_image_content(self):
        outcome = image_outcome()
        outcome.is_error = True
        self.assertTrue(encode(outcome).failed)


if __name__ == '__main__':
    unittest.main()
