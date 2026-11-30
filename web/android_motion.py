"""Package a video and its first frame in Android Motion Photo 1.0 format."""
import subprocess


XMP_APP1_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"


def motion_photo(ffmpeg, video):
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", "pipe:0",
         "-map", "0:v:0", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "2",
         "-threads", "1", "-f", "image2pipe", "-"],
        input=video, capture_output=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    cover = result.stdout
    if result.returncode or not (cover.startswith(b"\xff\xd8") and cover.endswith(b"\xff\xd9")):
        raise RuntimeError(result.stderr.decode(errors="replace") or "无法生成动态照片封面。")

    xmp = f"""<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
   xmlns:Camera="http://ns.google.com/photos/1.0/camera/"
   xmlns:Container="http://ns.google.com/photos/1.0/container/"
   xmlns:Item="http://ns.google.com/photos/1.0/container/item/"
   Camera:MotionPhoto="1" Camera:MotionPhotoVersion="1" Camera:MotionPhotoPresentationTimestampUs="0">
   <Container:Directory><rdf:Seq>
    <rdf:li rdf:parseType="Resource">
     <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Padding="0"/>
    </rdf:li>
    <rdf:li rdf:parseType="Resource">
     <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="{len(video)}"/>
    </rdf:li>
   </rdf:Seq></Container:Directory>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>"""
    payload = XMP_APP1_HEADER + xmp.encode("utf-8")
    app1 = b"\xff\xe1" + (2 + len(payload)).to_bytes(2, "big") + payload
    # Keep the JFIF header first when FFmpeg emits an APP0 segment.
    offset = 4 + int.from_bytes(cover[4:6], "big") if cover[2:4] == b"\xff\xe0" else 2
    return cover[:offset] + app1 + cover[offset:] + video


def filename(key):
    return f"LIVE_{key}_MP.jpg"
