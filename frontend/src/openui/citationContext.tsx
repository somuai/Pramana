import * as React from "react";
import type { CitationChunk } from "@/types/pramana";

export interface CitationContextValue {
  citations: CitationChunk[];
  activeChunkId: string | null;
  onCitationClick: (docName: string, pageNumber: number) => void;
}

const CitationContext = React.createContext<CitationContextValue>({
  citations: [],
  activeChunkId: null,
  onCitationClick: () => {},
});

export function CitationProvider({
  citations,
  activeChunkId,
  onCitationClick,
  children,
}: CitationContextValue & { children: React.ReactNode }) {
  const value = React.useMemo(
    () => ({ citations, activeChunkId, onCitationClick }),
    [citations, activeChunkId, onCitationClick],
  );
  return (
    <CitationContext.Provider value={value}>{children}</CitationContext.Provider>
  );
}

export function useCitationContext(): CitationContextValue {
  return React.useContext(CitationContext);
}
