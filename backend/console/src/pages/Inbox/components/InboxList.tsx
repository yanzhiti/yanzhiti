import { Pagination } from "@/components/ui";
import { PushMessageCard } from "./PushMessageCard";
import type { PushMessage } from "../types";
import styles from "../index.module.less";

interface InboxListProps {
  messages: PushMessage[];
  onMarkAsRead: (id: string) => void;
  onDelete: (id: string) => void;
  onView: (id: string) => void;
  selectedIds: string[];
  batchMode: boolean;
  onSelectChange: (id: string, checked: boolean) => void;
  page: number;
  total: number;
  pageSize: number;
  onPageChange: (page: number) => void;
}

export function InboxList({
  messages,
  onMarkAsRead,
  onDelete,
  onView,
  selectedIds,
  batchMode,
  onSelectChange,
  page,
  total,
  pageSize,
  onPageChange,
}: InboxListProps) {
  return (
    <div className={styles.cardList}>
      {messages.map((item: any) => (
        <PushMessageCard
          key={item.id}
          message={item}
          onMarkAsRead={onMarkAsRead}
          onDelete={onDelete}
          onView={onView}
          selected={selectedIds.includes(item.id)}
          onSelectChange={batchMode ? onSelectChange : undefined}
        />
      ))}
      <div className={styles.paginationWrap}>
        <Pagination
          current={page}
          total={total}
          pageSize={pageSize}
          onChange={onPageChange}
          showSizeChanger={false}
        />
      </div>
    </div>
  );
}
