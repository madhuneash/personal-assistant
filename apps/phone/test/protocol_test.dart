import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:assistant_phone/protocol.dart';

void main() {
  test('only https gateways are accepted', () {
    expect(parseGateway('pc.example.ts.net').toString(), 'https://pc.example.ts.net');
    expect(parseGateway('https://pc.example.ts.net/healthz').toString(), 'https://pc.example.ts.net');
    expect(parseGateway('http://pc.example.ts.net'), isNull);
    expect(parseGateway(''), isNull);
  });

  test('wav header describes the audio', () {
    final out = wav(Uint8List(100), 24000);
    expect(out.length, 144);
    final h = ByteData.sublistView(out);
    expect(h.getUint32(24, Endian.little), 24000);
    expect(h.getUint32(40, Endian.little), 100);
  });

  test('chunks are even sized and bounded, and no bytes are lost', () {
    final c = Chunker();
    final sizes = [...c.add(Uint8List(7001)), ...c.add(Uint8List(1))].map((e) => e.length).toList();
    expect(sizes.every((n) => n.isEven && n <= Chunker.maxBytes), isTrue);
    expect(sizes.reduce((a, b) => a + b), 7002);
  });
}
