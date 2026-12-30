import CoreLocation
import CryptoKit
import Foundation
import ImageIO
import Photos

struct Entry: Codable {
  let picture: String
  let movie: String?
  let date: Double
  let favorite: Bool
  let key: String
}
func check(_ yes: Bool, _ text: String) throws {
  if !yes {
    throw NSError(domain: "Mi2Apple", code: 1, userInfo: [NSLocalizedDescriptionKey: text])
  }
}
func authorize() throws {
  var status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
  if status == .notDetermined {
    let sem = DispatchSemaphore(value: 0)
    PHPhotoLibrary.requestAuthorization(for: .readWrite) { _ in sem.signal() }
    _ = sem.wait(timeout: .now() + 150)
    status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
  }
  try check(status == .authorized, "需要在 Mac 的照片权限中允许读写，以核对已有条目与导入结果。当前状态 \(status.rawValue)")
}
func location(_ path: String) -> CLLocation? {
  guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
    let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [String: Any],
    let gps = props["{GPS}"] as? [String: Any],
    let lat = gps["Latitude"] as? Double, let lon = gps["Longitude"] as? Double
  else { return nil }
  return CLLocation(
    latitude: (gps["LatitudeRef"] as? String == "S" ? -lat : lat),
    longitude: (gps["LongitudeRef"] as? String == "W" ? -lon : lon))
}
func findAlbum(_ name: String) throws -> PHAssetCollection? {
  let opt = PHFetchOptions()
  opt.predicate = NSPredicate(format: "title == %@", name)
  let matches = PHAssetCollection.fetchAssetCollections(
    with: .album, subtype: .albumRegular, options: opt)
  try check(matches.count < 2, "重名相簿，需要人工确认")
  return matches.firstObject
}
func name(_ path: String) -> String { URL(fileURLWithPath: path).lastPathComponent }
func locate(_ album: PHAssetCollection?) throws -> [String: String] {
  var found = [String: String]()
  guard let album = album else { return found }
  let rows = PHAsset.fetchAssets(in: album, options: nil)
  for i in 0..<rows.count {
    let asset = rows.object(at: i)
    for r in PHAssetResource.assetResources(for: asset) where r.type == .photo || r.type == .video {
      try check(found[r.originalFilename] == nil, "相簿内原文件名不唯一，停止导入")
      found[r.originalFilename] = asset.localIdentifier
    }
  }
  return found
}
func compare(_ resource: PHAssetResource, _ path: String) throws {
  let sem = DispatchSemaphore(value: 0)
  var digest = SHA256()
  var problem: Error?
  let opt = PHAssetResourceRequestOptions()
  opt.isNetworkAccessAllowed = true
  PHAssetResourceManager.default().requestData(
    for: resource, options: opt,
    dataReceivedHandler: { data in
      digest.update(data: data)
    },
    completionHandler: { error in
      problem = error
      sem.signal()
    })
  try check(sem.wait(timeout: .now() + 120) == .success, "回读超时")
  if let problem = problem { throw problem }
  let file = try Data(contentsOf: URL(fileURLWithPath: path), options: .mappedIfSafe)
  try check(digest.finalize() == SHA256.hash(data: file), "回读资源与输入不一致")
}
func run() throws {
  let args = CommandLine.arguments
  if args.count == 2 && args[1] == "auth" {
    try authorize()
    print("PhotoKit authorized")
    return
  }
  try check(args.count == 4 && ["add", "verify"].contains(args[1]), "参数不正确")
  try authorize()
  let url = URL(fileURLWithPath: args[2])
  let rows = try JSONDecoder().decode([Entry].self, from: Data(contentsOf: url))
  let title = args[3]
  try check(!rows.isEmpty && Set(rows.map { name($0.picture) }).count == rows.count, "批次为空或存在同名文件")
  let album = try findAlbum(title)
  let known = try locate(album)
  let pending = rows.filter { known[name($0.picture)] == nil }
  if args[1] == "add" && !pending.isEmpty {
    try PHPhotoLibrary.shared().performChangesAndWait {
      let ar: PHAssetCollectionChangeRequest
      if let album = album {
        ar = PHAssetCollectionChangeRequest(for: album)!
      } else {
        ar = PHAssetCollectionChangeRequest.creationRequestForAssetCollection(withTitle: title)
      }
      var created = [PHObjectPlaceholder]()
      for x in pending {
        let request = PHAssetCreationRequest.forAsset()
        let video = URL(fileURLWithPath: x.picture).pathExtension.lowercased() == "mp4"
        request.addResource(
          with: video ? .video : .photo, fileURL: URL(fileURLWithPath: x.picture), options: nil)
        if let movie = x.movie {
          request.addResource(
            with: .pairedVideo, fileURL: URL(fileURLWithPath: movie), options: nil)
        }
        request.creationDate = Date(timeIntervalSince1970: x.date)
        request.isFavorite = x.favorite
        if !video, let gps = location(x.picture) { request.location = gps }
        created.append(request.placeholderForCreatedAsset!)
      }
      ar.addAssets(created as NSArray)
    }
  }
  let current = try locate(findAlbum(title))
  var report = [[String: Any]]()
  for row in rows {
    guard let id = current[name(row.picture)],
      let asset = PHAsset.fetchAssets(withLocalIdentifiers: [id], options: nil).firstObject
    else {
      try check(false, "没有在目标相簿找到 " + name(row.picture))
      return
    }
    let res = PHAssetResource.assetResources(for: asset)
    let live = asset.mediaSubtypes.contains(.photoLive)
    try check(live == (row.movie != nil), "实况类型不匹配")
    let isVideo = asset.mediaType == .video
    guard let photo = res.first(where: { $0.type == (isVideo ? .video : .photo) }) else {
      try check(false, "缺少主资源")
      return
    }
    try compare(photo, row.picture)
    if let movie = row.movie {
      guard let pair = res.first(where: { $0.type == .pairedVideo }) else {
        try check(false, "缺少视频配对")
        return
      }
      try compare(pair, movie)
    }
    let delta = abs((asset.creationDate?.timeIntervalSince1970 ?? 0) - row.date)
    try check(delta < 1, "拍摄时间变化")
    var gpsOK = false
    if !isVideo, let gps = location(row.picture) {
      try check((asset.location?.distance(from: gps) ?? 1e8) < 2, "定位偏差超过 2 米")
      gpsOK = true
    }
    report.append([
      "id": id, "key": row.key, "name": name(row.picture), "live": live, "width": asset.pixelWidth,
      "height": asset.pixelHeight, "gpsChecked": gpsOK, "timeErrorSeconds": delta,
      "resourceMatch": true, "favoriteMatch": asset.isFavorite == row.favorite,
    ])
  }
  print(
    String(
      data: try JSONSerialization.data(withJSONObject: report, options: [.sortedKeys]),
      encoding: .utf8)!)
}
do { try run() } catch {
  fputs("\(error)\n", stderr)
  exit(1)
}
