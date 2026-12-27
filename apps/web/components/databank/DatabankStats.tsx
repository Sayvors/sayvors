"use client";

interface DatabankStatsProps {
  totalDatabanks: number;
  totalDocs: number;
  totalSize: string;
  processedCount: number;
}

export default function DatabankStats({ totalDatabanks, totalDocs, totalSize, processedCount }: DatabankStatsProps) {
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
      <div className="rounded-[8px] border-2 border-white bg-white/80 p-4">
        <p className="text-[10px] text-ink/65">Databanks</p>
        <p className="text-[22px] font-bold text-ink">{totalDatabanks}</p>
      </div>
      <div className="rounded-[8px] border-2 border-white bg-white/80 p-4">
        <p className="text-[10px] text-ink/65">Documents</p>
        <p className="text-[22px] font-bold text-ink">{totalDocs}</p>
      </div>
      <div className="rounded-[8px] border-2 border-white bg-white/80 p-4">
        <p className="text-[10px] text-ink/65">Total Size</p>
        <p className="text-[22px] font-bold text-ink">{totalSize}</p>
      </div>
      <div className="rounded-[8px] border-2 border-white bg-white/80 p-4">
        <p className="text-[10px] text-ink/65">Processed</p>
        <p className="text-[22px] font-bold text-ink dark:text-fog">{processedCount}</p>
      </div>
    </div>
  );
}
