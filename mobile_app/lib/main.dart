import 'package:flutter/material.dart';

import 'models/song.dart';
import 'services/drive_service.dart';
import 'services/player_controller.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const BKApexMusicApp());
}

class BKApexMusicApp extends StatelessWidget {
  const BKApexMusicApp({super.key});

  @override
  Widget build(BuildContext context) {
    const accent = Color(0xFF10B981);
    const bg = Color(0xFF090B10);
    const surface = Color(0xFF141824);

    return MaterialApp(
      title: 'BKApexMusic',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.dark,
        scaffoldBackgroundColor: bg,
        colorScheme: const ColorScheme.dark(
          primary: accent,
          secondary: Color(0xFF38BDF8),
          surface: surface,
        ),
        cardColor: surface,
      ),
      home: const HomeShell(),
    );
  }
}

class HomeShell extends StatefulWidget {
  const HomeShell({super.key});

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  final DriveService _drive = DriveService();
  late final MusicPlayerController _player;

  bool _checkingAuth = true;
  bool _loadingSongs = false;
  bool _downloadingAll = false;
  String? _error;

  List<Song> _songs = <Song>[];
  Set<String> _favorites = <String>{};
  List<MusicPlaylist> _playlists = <MusicPlaylist>[];
  Set<String> _cachedIds = <String>{};
  final Set<String> _downloadingIds = <String>{};

  String _search = '';
  String _filter = 'all'; // all | favorites | offline | youtube | drive | pl:...

  @override
  void initState() {
    super.initState();
    _player = MusicPlayerController(_drive)..addListener(_onPlayerUpdate);
    _bootstrap();
  }

  void _onPlayerUpdate() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _player.removeListener(_onPlayerUpdate);
    _player.dispose();
    super.dispose();
  }

  Future<void> _bootstrap() async {
    try {
      _cachedIds = await _drive.listCachedFileIds();
      final user = await _drive.signInSilently();
      if (user != null) {
        await _loadSongs();
      }
    } catch (e) {
      _error = e.toString();
    } finally {
      if (mounted) setState(() => _checkingAuth = false);
    }
  }

  Future<void> _handleSignIn() async {
    setState(() {
      _error = null;
      _loadingSongs = true;
    });
    try {
      final user = await _drive.signIn();
      if (user != null) {
        await _loadSongs();
      }
    } catch (e) {
      setState(() => _error = 'Đăng nhập thất bại: $e');
    } finally {
      if (mounted) setState(() => _loadingSongs = false);
    }
  }

  Future<void> _loadSongs() async {
    setState(() {
      _loadingSongs = true;
      _error = null;
    });
    try {
      final catalog = await _drive.fetchCatalog();
      final cached = await _drive.listCachedFileIds();
      setState(() {
        _songs = catalog.songs;
        _favorites = catalog.favorites;
        _playlists = catalog.playlists;
        _cachedIds = cached;
      });
    } catch (e) {
      setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _loadingSongs = false);
    }
  }

  Future<void> _toggleOffline(Song song) async {
    final id = song.driveFileId;
    if (_cachedIds.contains(id)) {
      await _drive.removeOffline(id);
      setState(() => _cachedIds.remove(id));
      _showSnack('Đã xóa bản offline: ${song.title}');
      return;
    }
    if (_downloadingIds.contains(id)) return;
    setState(() => _downloadingIds.add(id));
    try {
      await _drive.downloadForOffline(song);
      setState(() => _cachedIds.add(id));
      _showSnack('Đã tải nghe offline: ${song.title}');
    } catch (e) {
      _showSnack('Lỗi tải offline: $e');
    } finally {
      if (mounted) setState(() => _downloadingIds.remove(id));
    }
  }

  Future<void> _downloadAllOffline() async {
    if (_downloadingAll) return;
    final missing = _songs.where((s) => !_cachedIds.contains(s.driveFileId)).toList();
    if (missing.isEmpty) {
      _showSnack('Tất cả bài hát đã có sẵn offline rồi!');
      return;
    }
    setState(() => _downloadingAll = true);
    int ok = 0;
    try {
      for (final song in missing) {
        setState(() => _downloadingIds.add(song.driveFileId));
        try {
          await _drive.downloadForOffline(song);
          _cachedIds.add(song.driveFileId);
          ok++;
        } finally {
          if (mounted) setState(() => _downloadingIds.remove(song.driveFileId));
        }
      }
      _showSnack('Đã tải offline xong $ok/${missing.length} bài!');
    } catch (e) {
      _showSnack('Lỗi tải hàng loạt: $e');
    } finally {
      if (mounted) setState(() => _downloadingAll = false);
    }
  }

  void _showSnack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _openSettingsDialog() async {
    final currentId = await _drive.getFolderId();
    final cacheBytes = await _drive.totalCacheBytes();
    final cacheMb = (cacheBytes / (1024 * 1024)).toStringAsFixed(1);
    final ctrl = TextEditingController(text: currentId);
    if (!mounted) return;
    final saved = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Cài đặt & Bộ nhớ Offline'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Tài khoản: ${_drive.currentUser?.email ?? "Chưa đăng nhập"}',
              style: const TextStyle(fontSize: 13, color: Colors.white70),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: ctrl,
              decoration: const InputDecoration(
                labelText: 'Google Drive Folder ID',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 16),
            Text(
              'Cache offline: ${_cachedIds.length}/${_songs.length} bài ($cacheMb MB)',
              style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _downloadingAll
                        ? null
                        : () {
                            Navigator.pop(ctx, false);
                            _downloadAllOffline();
                          },
                    icon: const Icon(Icons.download_rounded, size: 18),
                    label: const Text('Tải tất cả'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _cachedIds.isEmpty
                        ? null
                        : () async {
                            await _drive.clearAllCache();
                            if (mounted) setState(() => _cachedIds.clear());
                            if (ctx.mounted) Navigator.pop(ctx, false);
                            _showSnack('Đã xóa toàn bộ bộ nhớ offline');
                          },
                    icon: const Icon(Icons.delete_outline, size: 18, color: Colors.redAccent),
                    label: const Text('Xóa cache', style: TextStyle(color: Colors.redAccent)),
                  ),
                ),
              ],
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () async {
              await _drive.signOut();
              if (ctx.mounted) Navigator.pop(ctx, false);
              if (mounted) setState(() => _songs = <Song>[]);
            },
            child: const Text('Đăng xuất', style: TextStyle(color: Colors.redAccent)),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Hủy'),
          ),
          FilledButton(
            onPressed: () async {
              await _drive.setFolderId(ctrl.text);
              if (ctx.mounted) Navigator.pop(ctx, true);
            },
            child: const Text('Lưu'),
          ),
        ],
      ),
    );
    if (saved == true) {
      await _loadSongs();
    }
  }

  List<Song> get _filteredSongs {
    final q = _search.trim().toLowerCase();
    return _songs.where((s) {
      if (_filter == 'favorites' && !_favorites.contains(s.id)) return false;
      if (_filter == 'offline' && !_cachedIds.contains(s.driveFileId)) return false;
      if (_filter == 'youtube' && s.source != 'youtube') return false;
      if (_filter == 'drive' && s.source != 'drive') return false;
      if (_filter.startsWith('pl:')) {
        final pl = _playlists.where((p) => p.id == _filter).firstOrNull;
        if (pl == null || !pl.songIds.contains(s.id)) return false;
      }
      if (q.isEmpty) return true;
      return s.title.toLowerCase().contains(q) || s.artist.toLowerCase().contains(q);
    }).toList();
  }

  @override
  Widget build(BuildContext context) {
    if (_checkingAuth) {
      return const Scaffold(body: Center(child: CircularProgressIndicator()));
    }

    if (_drive.currentUser == null) {
      return _buildSignInView();
    }

    final list = _filteredSongs;
    return Scaffold(
      appBar: AppBar(
        backgroundColor: const Color(0xFF0D111A),
        title: Row(
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(7),
              child: Image.asset(
                'assets/logo.png',
                width: 28,
                height: 28,
                fit: BoxFit.cover,
              ),
            ),
            const SizedBox(width: 10),
            const Text('BKApexMusic', style: TextStyle(fontWeight: FontWeight.bold)),
          ],
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.refresh_rounded),
            tooltip: 'Tải lại từ Drive',
            onPressed: _loadingSongs ? null : _loadSongs,
          ),
          IconButton(
            icon: const Icon(Icons.settings_outlined),
            tooltip: 'Cài đặt & Offline',
            onPressed: _openSettingsDialog,
          ),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
            child: TextField(
              onChanged: (v) => setState(() => _search = v),
              decoration: InputDecoration(
                hintText: 'Tìm bài hát, nghệ sĩ...',
                prefixIcon: const Icon(Icons.search_rounded),
                filled: true,
                fillColor: const Color(0xFF171C2B),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(999),
                  borderSide: BorderSide.none,
                ),
                contentPadding: const EdgeInsets.symmetric(vertical: 0),
              ),
            ),
          ),
          SizedBox(
            height: 40,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: 14),
              children: [
                _buildChip('Tất cả (${_songs.length})', 'all'),
                if (_favorites.isNotEmpty) _buildChip('♥ Yêu thích (${_favorites.length})', 'favorites'),
                _buildChip('Offline (${_cachedIds.length})', 'offline'),
                ..._playlists.map((p) => _buildChip('📂 ${p.name} (${p.songIds.length})', p.id)),
                _buildChip('YouTube', 'youtube'),
                _buildChip('Drive', 'drive'),
              ],
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(12),
              child: Text(_error!, style: const TextStyle(color: Colors.redAccent)),
            ),
          Expanded(
            child: _loadingSongs && _songs.isEmpty
                ? const Center(child: CircularProgressIndicator())
                : RefreshIndicator(
                    onRefresh: _loadSongs,
                    child: list.isEmpty
                        ? ListView(
                            children: const [
                              SizedBox(height: 120),
                              Center(
                                child: Text(
                                  'Không có bài hát nào.',
                                  style: TextStyle(color: Colors.white54),
                                ),
                              ),
                            ],
                          )
                        : ListView.builder(
                            padding: const EdgeInsets.only(bottom: 16),
                            itemCount: list.length,
                            itemBuilder: (_, idx) {
                              final song = list[idx];
                              final active =
                                  _player.currentSong?.driveFileId == song.driveFileId;
                              final isCached = _cachedIds.contains(song.driveFileId);
                              final isDownloading =
                                  _downloadingIds.contains(song.driveFileId);
                              return ListTile(
                                selected: active,
                                selectedTileColor: const Color(0x2410B981),
                                leading: _ThumbBox(url: song.thumbnailUrl, active: active),
                                title: Text(
                                  song.title,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontWeight: FontWeight.w600,
                                    color: active ? const Color(0xFF10B981) : Colors.white,
                                  ),
                                ),
                                subtitle: Text(
                                  '${song.displayArtist}${song.formattedSize.isNotEmpty ? " • ${song.formattedSize}" : ""}',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(fontSize: 12.5, color: Colors.white60),
                                ),
                                trailing: isDownloading
                                    ? const SizedBox(
                                        width: 22,
                                        height: 22,
                                        child: CircularProgressIndicator(strokeWidth: 2),
                                      )
                                    : IconButton(
                                        icon: Icon(
                                          isCached
                                              ? Icons.offline_pin_rounded
                                              : Icons.download_for_offline_outlined,
                                          color: isCached
                                              ? const Color(0xFF10B981)
                                              : Colors.white54,
                                        ),
                                        onPressed: () => _toggleOffline(song),
                                      ),
                                onTap: () => _player.playSong(song, fromQueue: list),
                              );
                            },
                          ),
                  ),
          ),
          if (_player.currentSong != null) _buildMiniPlayer(),
        ],
      ),
    );
  }

  Widget _buildChip(String label, String key) {
    final selected = _filter == key;
    return Padding(
      padding: const EdgeInsets.only(right: 8),
      child: ChoiceChip(
        label: Text(label),
        selected: selected,
        onSelected: (_) => setState(() => _filter = key),
        selectedColor: const Color(0xFF10B981),
        labelStyle: TextStyle(
          color: selected ? Colors.black : Colors.white70,
          fontWeight: FontWeight.w600,
          fontSize: 12.5,
        ),
      ),
    );
  }

  Widget _buildSignInView() {
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Container(
                width: 92,
                height: 92,
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(24),
                  boxShadow: const [
                    BoxShadow(
                      color: Color(0x55E11D48),
                      blurRadius: 28,
                      spreadRadius: 2,
                    ),
                  ],
                ),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(24),
                  child: Image.asset('assets/logo.png', fit: BoxFit.cover),
                ),
              ),
              const SizedBox(height: 24),
              const Text(
                'BKApexMusic',
                style: TextStyle(fontSize: 28, fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 8),
              const Text(
                'Nghe nhạc trực tiếp & offline từ kho Google Drive cá nhân của bạn.',
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.white60, fontSize: 14),
              ),
              if (_error != null) ...[
                const SizedBox(height: 16),
                Text(_error!, style: const TextStyle(color: Colors.redAccent)),
              ],
              const SizedBox(height: 32),
              SizedBox(
                width: double.infinity,
                height: 50,
                child: FilledButton.icon(
                  onPressed: _loadingSongs ? null : _handleSignIn,
                  icon: const Icon(Icons.login_rounded),
                  label: const Text(
                    'Đăng nhập bằng Google Drive',
                    style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildMiniPlayer() {
    final song = _player.currentSong!;
    return GestureDetector(
      onTap: _openFullPlayer,
      child: Container(
        decoration: const BoxDecoration(
          color: Color(0xFF141824),
          border: Border(top: BorderSide(color: Colors.white12)),
        ),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        child: SafeArea(
          top: false,
          child: Row(
            children: [
              _ThumbBox(url: song.thumbnailUrl, active: true),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      song.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14),
                    ),
                    Text(
                      _player.isLoadingTrack ? 'Đang tải từ Drive...' : song.displayArtist,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(color: Colors.white60, fontSize: 12),
                    ),
                  ],
                ),
              ),
              IconButton(
                icon: Icon(
                  _player.isPlaying ? Icons.pause_circle_filled : Icons.play_circle_filled,
                  size: 38,
                  color: const Color(0xFF10B981),
                ),
                onPressed: _player.togglePlayPause,
              ),
              IconButton(
                icon: const Icon(Icons.skip_next_rounded, size: 28),
                onPressed: _player.playNext,
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openFullPlayer() {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: const Color(0xFF0D131D),
      builder: (_) => _FullPlayerSheet(
        player: _player,
        isCached: (id) => _cachedIds.contains(id),
        onToggleOffline: _toggleOffline,
      ),
    );
  }
}

class _FullPlayerSheet extends StatelessWidget {
  final MusicPlayerController player;
  final bool Function(String id) isCached;
  final Future<void> Function(Song song) onToggleOffline;

  const _FullPlayerSheet({
    required this.player,
    required this.isCached,
    required this.onToggleOffline,
  });

  String _fmt(Duration d) {
    final m = d.inMinutes;
    final s = (d.inSeconds % 60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  void _pickSleepTimer(BuildContext context) {
    showModalBottomSheet<void>(
      context: context,
      backgroundColor: const Color(0xFF141824),
      builder: (ctx) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const ListTile(
              title: Text('⏱ Hẹn giờ tắt nhạc', style: TextStyle(fontWeight: FontWeight.bold)),
            ),
            ListTile(
              title: const Text('Tắt hẹn giờ'),
              onTap: () {
                player.setSleepMinutes(null);
                Navigator.pop(ctx);
              },
            ),
            for (final mins in [15, 30, 60])
              ListTile(
                title: Text('Sau $mins phút'),
                onTap: () {
                  player.setSleepMinutes(mins);
                  Navigator.pop(ctx);
                },
              ),
            ListTile(
              title: const Text('Dừng sau khi hết bài hiện tại'),
              onTap: () {
                player.setSleepMinutes(null, endOfTrack: true);
                Navigator.pop(ctx);
              },
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: player,
      builder: (context, _) {
        final song = player.currentSong;
        if (song == null) return const SizedBox.shrink();
        final cached = isCached(song.driveFileId);
        final sleepLabel = player.sleepLabel;
        return SafeArea(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(24, 16, 24, 28),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 42,
                  height: 4,
                  decoration: BoxDecoration(
                    color: Colors.white24,
                    borderRadius: BorderRadius.circular(99),
                  ),
                ),
                const SizedBox(height: 24),
                ClipRRect(
                  borderRadius: BorderRadius.circular(22),
                  child: Container(
                    width: 240,
                    height: 240,
                    color: Colors.black,
                    child: song.thumbnailUrl != null
                        ? Image.network(
                            song.thumbnailUrl!,
                            fit: BoxFit.cover,
                            errorBuilder: (context, error, stackTrace) =>
                                Image.asset('assets/logo.png', fit: BoxFit.cover),
                          )
                        : Image.asset('assets/logo.png', fit: BoxFit.cover),
                  ),
                ),
                const SizedBox(height: 24),
                Text(
                  song.title,
                  textAlign: TextAlign.center,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 19, fontWeight: FontWeight.bold),
                ),
                const SizedBox(height: 6),
                Text(
                  song.displayArtist,
                  style: const TextStyle(color: Colors.white60, fontSize: 14),
                ),
                if (player.errorMessage != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    player.errorMessage!,
                    textAlign: TextAlign.center,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(color: Colors.redAccent, fontSize: 12),
                  ),
                ],
                const SizedBox(height: 20),
                StreamBuilder<Duration?>(
                  stream: player.player.durationStream,
                  builder: (_, durSnap) {
                    return StreamBuilder<Duration>(
                      stream: player.player.positionStream,
                      builder: (_, posSnap) {
                        final pos = posSnap.data ?? Duration.zero;
                        final dur = durSnap.data ?? player.player.duration ?? Duration.zero;
                        final maxMs = dur.inMilliseconds > 0 ? dur.inMilliseconds.toDouble() : 1.0;
                        return Column(
                          children: [
                            Slider(
                              value: pos.inMilliseconds.clamp(0, maxMs.toInt()).toDouble(),
                              max: maxMs,
                              onChanged: (v) => player.player.seek(Duration(milliseconds: v.toInt())),
                            ),
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Text(_fmt(pos), style: const TextStyle(fontSize: 12, color: Colors.white54)),
                                Text(_fmt(dur), style: const TextStyle(fontSize: 12, color: Colors.white54)),
                              ],
                            ),
                          ],
                        );
                      },
                    );
                  },
                ),
                const SizedBox(height: 12),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    IconButton(
                      icon: Icon(
                        Icons.shuffle_rounded,
                        color: player.isShuffle ? const Color(0xFF10B981) : Colors.white54,
                      ),
                      onPressed: player.toggleShuffle,
                    ),
                    IconButton(
                      icon: const Icon(Icons.skip_previous_rounded, size: 36),
                      onPressed: player.playPrevious,
                    ),
                    IconButton(
                      icon: Icon(
                        player.isPlaying
                            ? Icons.pause_circle_filled_rounded
                            : Icons.play_circle_filled_rounded,
                        size: 66,
                        color: const Color(0xFF10B981),
                      ),
                      onPressed: player.togglePlayPause,
                    ),
                    IconButton(
                      icon: const Icon(Icons.skip_next_rounded, size: 36),
                      onPressed: player.playNext,
                    ),
                    IconButton(
                      icon: Icon(
                        Icons.repeat_rounded,
                        color: player.isRepeat ? const Color(0xFF10B981) : Colors.white54,
                      ),
                      onPressed: player.toggleRepeat,
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                  children: [
                    TextButton.icon(
                      onPressed: () => onToggleOffline(song),
                      icon: Icon(cached ? Icons.offline_pin_rounded : Icons.download_rounded),
                      label: Text(cached ? 'Đã lưu offline' : 'Tải offline'),
                    ),
                    TextButton.icon(
                      onPressed: () => _pickSleepTimer(context),
                      icon: Icon(
                        Icons.bedtime_outlined,
                        color: sleepLabel != null ? const Color(0xFF10B981) : null,
                      ),
                      label: Text(sleepLabel != null ? 'Hẹn giờ: $sleepLabel' : 'Hẹn giờ ngủ'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _ThumbBox extends StatelessWidget {
  final String? url;
  final bool active;

  const _ThumbBox({required this.url, required this.active});

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(10),
      child: Container(
        width: 46,
        height: 46,
        color: active ? const Color(0x3810B981) : const Color(0xFF1A2234),
        child: url != null && url!.isNotEmpty
            ? Image.network(
                url!,
                fit: BoxFit.cover,
                errorBuilder: (context, error, stackTrace) => _icon(),
              )
            : _icon(),
      ),
    );
  }

  Widget _icon() => const Icon(Icons.music_note_rounded, color: Color(0xFF10B981));
}
