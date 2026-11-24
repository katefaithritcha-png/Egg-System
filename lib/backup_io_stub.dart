import 'dart:typed_data';

Future<String> saveBackupBytesFile({
  required String fileName,
  required Uint8List bytes,
}) async {
  throw UnsupportedError('Backup save is not supported on this platform.');
}

Future<({String name, Uint8List bytes})?> pickBackupFile() async {
  throw UnsupportedError('Backup restore is not supported on this platform.');
}
