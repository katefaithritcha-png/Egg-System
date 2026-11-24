import 'dart:typed_data';

import 'backup_io_stub.dart'
    if (dart.library.html) 'backup_io_web.dart'
    if (dart.library.io) 'backup_io_io.dart' as impl;

/// Save backup bytes (ZIP) for the user (web download or Android file).
Future<String> saveBackupBytesFile({
  required String fileName,
  required List<int> bytes,
}) {
  return impl.saveBackupBytesFile(
    fileName: fileName,
    bytes: Uint8List.fromList(bytes),
  );
}

/// Pick a backup ZIP/JSON file and return its raw bytes, or null if cancelled.
Future<({String name, Uint8List bytes})?> pickBackupFile() {
  return impl.pickBackupFile();
}
