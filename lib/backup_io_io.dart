import 'dart:io';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

Future<String> saveBackupBytesFile({
  required String fileName,
  required Uint8List bytes,
}) async {
  final Directory dir = await getApplicationDocumentsDirectory();
  final File file = File('${dir.path}${Platform.pathSeparator}$fileName');
  await file.writeAsBytes(bytes, flush: true);
  try {
    await OpenFilex.open(file.path);
  } catch (_) {}
  return file.path;
}

Future<({String name, Uint8List bytes})?> pickBackupFile() async {
  final FilePickerResult? result = await FilePicker.platform.pickFiles(
    type: FileType.custom,
    allowedExtensions: <String>['zip', 'json'],
    withData: true,
  );
  if (result == null || result.files.isEmpty) {
    return null;
  }
  final PlatformFile file = result.files.first;
  Uint8List? bytes = file.bytes;
  if (bytes == null || bytes.isEmpty) {
    final String? path = file.path;
    if (path == null || path.isEmpty) {
      return null;
    }
    bytes = await File(path).readAsBytes();
  }
  return (name: file.name, bytes: bytes);
}
