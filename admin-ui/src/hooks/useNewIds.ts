import { useEffect, useRef, useState } from "react";

const NONE = new Set<string | number>();

export function useNewIds(ids: (string | number)[]) {
  const previous = useRef<(string | number)[]>([]);
  const [fresh, setFresh] = useState(NONE);

  useEffect(() => {
    const before = previous.current;
    previous.current = ids;
    const first = before[0];
    if (first === undefined || ids[0] === first) return;
    const at = ids.indexOf(first);
    setFresh(at > 0 ? new Set(ids.slice(0, at)) : NONE);
  }, [ids]);

  return fresh;
}
