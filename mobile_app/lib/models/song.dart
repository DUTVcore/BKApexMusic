class Song {
  final String id;
  final String title;
  final String artist;
  final int? duration;
  final String source;
  final String? sourceUrl;
  final String? thumbnailUrl;
  final String driveFileId;
  final String fileName;
  final int? size;
  final String? addedAt;

  const Song({
    required this.id,
    required this.title,
    required this.artist,
    this.duration,
    required this.source,
    this.sourceUrl,
    this.thumbnailUrl,
    required this.driveFileId,
    required this.fileName,
    this.size,
    this.addedAt,
  });

  factory Song.fromJson(Map<String, dynamic> json) {
    final fileName = (json['file_name'] ?? '').toString();
    final title = (json['title'] ?? '').toString().trim();
    return Song(
      id: (json['id'] ?? json['drive_file_id'] ?? '').toString(),
      title: title.isNotEmpty ? title : fileName,
      artist: (json['artist'] ?? '').toString().trim(),
      duration: json['duration'] is int ? json['duration'] as int : null,
      source: (json['source'] ?? 'drive').toString(),
      sourceUrl: json['source_url']?.toString(),
      thumbnailUrl: json['thumbnail_url']?.toString(),
      driveFileId: (json['drive_file_id'] ?? '').toString(),
      fileName: fileName,
      size: json['size'] is int ? json['size'] as int : int.tryParse('${json['size']}'),
      addedAt: json['added_at']?.toString(),
    );
  }

  String get displayArtist => artist.isNotEmpty ? artist : 'Google Drive';

  String get formattedSize {
    if (size == null || size! <= 0) return '';
    return '${(size! / (1024 * 1024)).toStringAsFixed(1)} MB';
  }
}
