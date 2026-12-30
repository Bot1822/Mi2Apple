import AVFoundation
import AppKit
import Foundation
import ImageIO
import Photos

func check(_ ok: Bool, _ message: String) throws {
  if !ok {
    throw NSError(domain: "Mi2Apple", code: 1, userInfo: [NSLocalizedDescriptionKey: message])
  }
}
func remux(_ src: URL, _ dst: URL, _ id: String, _ seconds: Double) throws {
  let asset = AVURLAsset(url: src)
  let reader = try AVAssetReader(asset: asset)
  let writer = try AVAssetWriter(outputURL: dst, fileType: .mov)
  writer.movieTimeScale = 60000
  let item = AVMutableMetadataItem()
  item.identifier = .quickTimeMetadataContentIdentifier
  item.value = id as NSString
  item.dataType = kCMMetadataBaseDataType_UTF8 as String
  writer.metadata = [item]
  var tracks = [(AVAssetReaderTrackOutput, AVAssetWriterInput)]()
  for track in asset.tracks where track.mediaType == .video || track.mediaType == .audio {
    let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
    let format = track.formatDescriptions[0] as! CMFormatDescription
    let input = AVAssetWriterInput(
      mediaType: track.mediaType, outputSettings: nil, sourceFormatHint: format)
    if track.mediaType == .video {
      input.transform = track.preferredTransform
      input.mediaTimeScale = track.naturalTimeScale
    }
    try check(reader.canAdd(output) && writer.canAdd(input), "不支持该音视频编码")
    reader.add(output)
    writer.add(input)
    tracks.append((output, input))
  }
  try check(
    !asset.tracks(withMediaType: .video).isEmpty && seconds >= 0
      && seconds < asset.duration.seconds, "无视频或封面时间超界")
  let key = "com.apple.quicktime.still-image-time"
  let spec = [
    [
      kCMMetadataFormatDescriptionMetadataSpecificationKey_Identifier as String: "mdta/" + key,
      kCMMetadataFormatDescriptionMetadataSpecificationKey_DataType as String:
        kCMMetadataBaseDataType_SInt8 as String,
    ]
  ]
  var desc: CMFormatDescription?
  let status = CMMetadataFormatDescriptionCreateWithMetadataSpecifications(
    allocator: kCFAllocatorDefault, metadataType: kCMMetadataFormatType_Boxed,
    metadataSpecifications: spec as CFArray, formatDescriptionOut: &desc)
  try check(status == 0, "无法创建封面时间轨道")
  let meta = AVAssetWriterInput(mediaType: .metadata, outputSettings: nil, sourceFormatHint: desc)
  let adaptor = AVAssetWriterInputMetadataAdaptor(assetWriterInput: meta)
  writer.add(meta)
  try check(reader.startReading() && writer.startWriting(), "无法开始封装")
  writer.startSession(atSourceTime: .zero)
  let marker = AVMutableMetadataItem()
  marker.keySpace = .quickTimeMetadata
  marker.key = key as NSString
  marker.value = NSNumber(value: Int8(0))
  marker.dataType = kCMMetadataBaseDataType_SInt8 as String
  let range = CMTimeRange(
    start: CMTime(seconds: seconds, preferredTimescale: 1_000_000),
    duration: CMTime(value: 1, timescale: 30))
  try check(adaptor.append(AVTimedMetadataGroup(items: [marker], timeRange: range)), "写入封面时间失败")
  meta.markAsFinished()
  let deadline = Date().addingTimeInterval(90)
  while !tracks.isEmpty {
    try check(
      Date() < deadline && writer.status == .writing, writer.error?.localizedDescription ?? "写入超时")
    var progress = false
    for i in tracks.indices.reversed() {
      let (output, input) = tracks[i]
      guard input.isReadyForMoreMediaData else { continue }
      progress = true
      if let sample = output.copyNextSampleBuffer() {
        try check(input.append(sample), writer.error?.localizedDescription ?? "复制数据失败")
      } else {
        input.markAsFinished()
        tracks.remove(at: i)
      }
    }
    if !progress { Thread.sleep(forTimeInterval: 0.002) }
  }
  try check(reader.status == .completed, reader.error?.localizedDescription ?? "读取失败")
  let done = DispatchSemaphore(value: 0)
  writer.finishWriting { done.signal() }
  try check(
    done.wait(timeout: .now() + 30) == .success && writer.status == .completed,
    writer.error?.localizedDescription ?? "封装失败")
}

func props(_ url: URL) throws -> NSDictionary {
  guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
    let dict = CGImageSourceCopyPropertiesAtIndex(src, 0, nil)
  else { throw NSError(domain: "Invalid image", code: 1) }
  return dict as NSDictionary
}
func validate(_ original: URL, _ jpg: URL, _ mov: URL, _ uuid: String) throws {
  let a = try props(original)
  let b = try props(jpg)
  func pixels(_ path: URL) throws -> Data {
    guard let source = CGImageSourceCreateWithURL(path as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(
        source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
      let data = image.dataProvider?.data
    else { throw NSError(domain: "JPEG decode", code: 1) }
    return data as Data
  }
  try check(try pixels(original) == pixels(jpg), "静态图像素发生变化")
  for key in ["PixelWidth", "PixelHeight", "Orientation", "ProfileName", "{GPS}", "{TIFF}"] {
    try check(a[key] as? NSObject == b[key] as? NSObject, "元数据变化 " + key)
  }
  let exif = a["{Exif}"] as? NSDictionary ?? [:]
  let after = b["{Exif}"] as? NSDictionary ?? [:]
  for key in exif.allKeys as! [String] where key != "MakerNote" {
    try check(exif[key] as? NSObject == after[key] as? NSObject, "EXIF变化 " + key)
  }
  let maker = (b["{MakerApple}"] as? NSDictionary)?["17"] as? String
  print("EXIF=\(exif.count) GPS=\(a["{GPS}"] != nil) MakerID=\(maker == uuid)")
  let movie = AVURLAsset(url: mov)
  try check(
    movie.metadata.contains {
      $0.identifier == .quickTimeMetadataContentIdentifier && $0.stringValue == uuid
    } && !movie.tracks(withMediaType: .metadata).isEmpty, "配对视频缺少元数据")
  var finished = false
  var valid = false
  PHLivePhoto.request(
    withResourceFileURLs: [jpg, mov], placeholderImage: nil, targetSize: .zero,
    contentMode: .aspectFit
  ) { live, info in
    if (info[PHLivePhotoInfoIsDegradedKey] as? Bool) == true { return }
    if let err = info[PHLivePhotoInfoErrorKey] { print(err) }
    valid = live != nil
    finished = true
  }
  let end = Date().addingTimeInterval(30)
  while !finished && Date() < end { RunLoop.current.run(until: Date().addingTimeInterval(0.05)) }
  try check(valid && maker == uuid, "PhotoKit 未确认实况照片或配对标记无效")
  print("PHLivePhoto OK")
}

let args = CommandLine.arguments
do {
  let url = { (i: Int) in URL(fileURLWithPath: args[i]) }
  if args[1] == "remux" {
    try remux(url(2), url(3), args[4], Double(args[5]) ?? -1)
  } else {
    try validate(url(2), url(3), url(4), args[5])
  }
} catch {
  fputs("\(error.localizedDescription)\n", stderr)
  exit(1)
}
