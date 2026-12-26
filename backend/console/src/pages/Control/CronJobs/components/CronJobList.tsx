import { Card, Table } from "@/components/ui";
import type { ColumnsType } from "@/components/ui/types";
import type { CronJobSpecOutput } from "../../../../api/types";
import styles from "../index.module.less";

type CronJob = CronJobSpecOutput;

interface CronJobListProps {
  columns: ColumnsType<CronJob>;
  dataSource: CronJob[];
  loading: boolean;
}

export function CronJobList({
  columns,
  dataSource,
  loading,
}: CronJobListProps) {
  return (
    <Card className={styles.tableCard} bodyStyle={{ padding: 0 }}>
      <Table
        columns={columns as any}
        dataSource={dataSource}
        loading={loading}
        rowKey="id"
        scroll={{ x: 2840 }}
        pagination={{
          pageSize: 10,
          showSizeChanger: false,
        }}
      />
    </Card>
  );
}
