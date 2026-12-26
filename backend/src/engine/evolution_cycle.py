# --- IMPORT ADDED ABOVE THIS LINE (keep existing imports) ---
from src.core.metrics import PerformanceMetrics

# ... existing class definitions ...

    def execute(self, config: Dict[str, Any]) -> PerformanceMetrics:
        # ... existing logic ...
        
        metrics = self.run_single_step()
        
        # Record the duration of this cycle into global baseline
        self.metrics.record(duration=metrics.duration, success=True)
        return metrics
