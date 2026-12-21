import 'dart:convert';
import 'dart:io';

import 'package:google_sign_in/google_sign_in.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../models/song.dart';

class DriveService {
  static const String defaultFolderId = '1QMCc9RfdJ-uz0XnK5BAU1yQ0e-Jue5ay';
  static const String serverClientId =
      '499768808552-hrco91atebfjncel7vc242osokrfe92g.apps.googleusercontent.com';
  static const String _prefFolderKey = 'drive_folder_id';
  static const String _driveScope = 'https://www.googleapis.com/auth/drive.readonly';
  static const List<String> _scopes = <String>[_driveScope];

  final GoogleSignIn _googleSignIn = GoogleSignIn.instance;
  bool _initialized = false;

  GoogleSignInAccount? currentUser;

  Future<void> _ensureInitialized() async {
    if (_initialized) return;
    await _googleSignIn.initialize(serverClientId: serverClientId);
    _initialized = true;
  }

  Future<String> getFolderId() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_prefFolderKey) ?? defaultFolderId;
  }

  Future<void> setFolderId(String folderId) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_prefFolderKey, folderId.trim());
  }

  Future<GoogleSignInAccount?> signInSilently() async {
    await _ensureInitialized();
    final future = _googleSignIn.attemptLightweightAuthentication();
    currentUser = future != null ? await future : null;
    return currentUser;
  }

  Future<GoogleSignInAccount?> signIn() async {
    await _ensureInitialized();
    final user = await _googleSignIn.authenticate(scopeHint: _scopes);
    await user.authorizationClient.authorizeScopes(_scopes);
    currentUser = user;
    return currentUser;
  }

  Future<void> signOut() async {
    await _ensureInitialized();
    await _googleSignIn.signOut();
    currentUser = null;
  }

  Future<Map<String, String>> authHeaders() async {
    final user = currentUser ?? await signInSilently();
    if (user == null) {
      throw Exception('Chưa đăng nhập tài khoản Google.');
    }
    final existing = await user.authorizationClient.authorizationHeaders(_scopes);
    if (existing != null) {
      return existing;
    }
    final auth = await user.authorizationClient.authorizeScopes(_scopes);
    return <String, String>{'Authorization': 'Bearer ${auth.accessToken}'};
  }

  Uri mediaUri(String driveFileId) {
    return Uri.parse(
      'https://www.googleapis.com/drive/v3/files/$driveFileId?alt=media',
    );
  }

  /// Đọc danh sách bài hát, yêu thích và playlist từ `catalog.json` trong folder Drive.
  Future<CatalogData> fetchCatalog() async {
    final folderId = await getFolderId();
    final headers = await authHeaders();

    final catalogId = await _findCatalogFileId(folderId, headers);
    if (catalogId != null) {
      final resp = await http.get(mediaUri(catalogId), headers: headers);
      if (resp.statusCode == 200) {
        final decoded = jsonDecode(utf8.decode(resp.bodyBytes)) as Map<String, dynamic>;
        final rawSongs = (decoded['songs'] as List<dynamic>? ?? <dynamic>[]);
        final songs = rawSongs
            .whereType<Map<String, dynamic>>()
            .map(Song.fromJson)
            .where((s) => s.driveFileId.isNotEmpty)
            .toList()
            .reversed
            .toList();
        final favs = (decoded['favorites'] as List<dynamic>? ?? <dynamic>[])
            .map((e) => e.toString())
            .toSet();
        final playlists = (decoded['playlists'] as List<dynamic>? ?? <dynamic>[])
            .whereType<Map<String, dynamic>>()
            .map(MusicPlaylist.fromJson)
            .where((p) => p.id.isNotEmpty)
            .toList();
        return CatalogData(songs: songs, favorites: favs, playlists: playlists);
      }
    }

    final fallback = await _listAudioFilesFallback(folderId, headers);
    return CatalogData(songs: fallback);
  }

  Future<String?> _findCatalogFileId(
    String folderId,
    Map<String, String> headers,
  ) async {
    final q = "name = 'catalog.json' and '$folderId' in parents and trashed = false";
    final uri = Uri.https('www.googleapis.com', '/drive/v3/files', {
      'q': q,
      'fields': 'files(id, name)',
      'pageSize': '1',
    });
    final resp = await http.get(uri, headers: headers);
    if (resp.statusCode != 200) {
      throw Exception('Không truy cập được Google Drive (HTTP ${resp.statusCode})');
    }
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    final files = (data['files'] as List<dynamic>? ?? <dynamic>[]);
    if (files.isEmpty) return null;
    return (files.first as Map<String, dynamic>)['id']?.toString();
  }

  Future<List<Song>> _listAudioFilesFallback(
    String folderId,
    Map<String, String> headers,
  ) async {
    final q = "'$folderId' in parents and mimeType contains 'audio/' and trashed = false";
    final uri = Uri.https('www.googleapis.com', '/drive/v3/files', {
      'q': q,
      'fields': 'files(id, name, size, createdTime)',
      'pageSize': '200',
    });
    final resp = await http.get(uri, headers: headers);
    if (resp.statusCode != 200) {
      throw Exception('Không quét được thư mục Drive (HTTP ${resp.statusCode})');
    }
    final data = jsonDecode(resp.body) as Map<String, dynamic>;
    final files = (data['files'] as List<dynamic>? ?? <dynamic>[]);
    return files.whereType<Map<String, dynamic>>().map((f) {
      final name = (f['name'] ?? '').toString();
      final stem = name.contains('.') ? name.substring(0, name.lastIndexOf('.')) : name;
      String artist = '';
      String title = stem;
      if (stem.contains(' - ')) {
        final parts = stem.split(' - ');
        artist = parts.first.trim();
        title = parts.sublist(1).join(' - ').trim();
      }
      return Song(
        id: 'drive:${f['id']}',
        title: title,
        artist: artist,
        source: 'drive',
        driveFileId: (f['id'] ?? '').toString(),
        fileName: name,
        size: int.tryParse('${f['size']}'),
        addedAt: f['createdTime']?.toString(),
      );
    }).toList();
  }

  // ----------------------------------------------------------- offline cache
  Future<Directory> _cacheDir() async {
    final docs = await getApplicationDocumentsDirectory();
    final dir = Directory('${docs.path}/music_cache');
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    return dir;
  }

  Future<File> cachedFileFor(String driveFileId) async {
    final dir = await _cacheDir();
    return File('${dir.path}/$driveFileId.mp3');
  }

  Future<Set<String>> listCachedFileIds() async {
    final dir = await _cacheDir();
    final ids = <String>{};
    await for (final entity in dir.list()) {
      if (entity is File && entity.path.endsWith('.mp3')) {
        final name = entity.uri.pathSegments.last;
        ids.add(name.substring(0, name.length - 4));
      }
    }
    return ids;
  }

  Future<int> totalCacheBytes() async {
    final dir = await _cacheDir();
    int total = 0;
    await for (final entity in dir.list()) {
      if (entity is File && entity.path.endsWith('.mp3')) {
        total += await entity.length();
      }
    }
    return total;
  }

  Future<void> clearAllCache() async {
    final dir = await _cacheDir();
    await for (final entity in dir.list()) {
      if (entity is File) {
        await entity.delete();
      }
    }
  }

  Future<File> downloadForOffline(Song song) async {
    final target = await cachedFileFor(song.driveFileId);
    if (await target.exists() && await target.length() > 0) {
      return target;
    }
    final headers = await authHeaders();
    final request = http.Request('GET', mediaUri(song.driveFileId))
      ..headers.addAll(headers);
    final streamed = await request.send();
    if (streamed.statusCode != 200) {
      throw Exception('Tải offline thất bại (HTTP ${streamed.statusCode})');
    }
    final tmp = File('${target.path}.part');
    final sink = tmp.openWrite();
    await streamed.stream.pipe(sink);
    await sink.close();
    return tmp.rename(target.path);
  }

  Future<void> removeOffline(String driveFileId) async {
    final target = await cachedFileFor(driveFileId);
    if (await target.exists()) {
      await target.delete();
    }
  }
}
