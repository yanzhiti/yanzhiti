import { List } from "@/components/ui";
import { GitBranch } from "lucide-react";
import type { ProjectListItem } from "../../api/modules/codingProject";
import styles from "./index.module.less";

function RecentProjects({
  projects,
  onSelect,
}: {
  projects: ProjectListItem[];
  onSelect: (path: string) => void;
}) {
  if (projects.length === 0) return null;
  return (
    <div className={styles.recentWrap}>
      <div className={styles.recentTitle}>Recent</div>
      <List
        size="small"
        dataSource={projects}
        renderItem={(item: any) => (
          <List.Item
            className={`${styles.recentItem} ${
              item.is_active ? styles.recentItemActive : ""
            }`}
            onClick={() => onSelect(item.path)}
          >
            <GitBranch size={13} className={styles.recentIcon} />
            <span className={styles.recentName}>{item.name}</span>
            <span className={styles.recentPath}>{item.path}</span>
          </List.Item>
        )}
      />
    </div>
  );
}

export default RecentProjects;
