import { useEffect, useState } from "react";
import { apiClient } from "../api/client";

export default function PrivateAvatar({ src, alt, ...props }) {
  const [image, setImage] = useState(null);

  useEffect(() => {
    if (!/^\/uploads\/profile_pictures\/[\w.-]+$/.test(src || "")) return;
    const controller = new AbortController();
    let objectUrl;
    apiClient.downloadFile(src, { signal: controller.signal, redirectOnUnauthorized: false }).then((blob) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setImage({ src, objectUrl });
    }).catch(() => {});
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [src]);

  return image?.src === src ? <img {...props} src={image.objectUrl} alt={alt} /> : null;
}
