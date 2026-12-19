"""LIFE-LINK AI dashcam detector: video -> rule engine -> incident reports."""
from .rules import AccidentRuleEngine, RuleConfig
from .types import DetectedEvent, Observation

__all__ = ["AccidentRuleEngine", "RuleConfig", "DetectedEvent", "Observation"]
__version__ = "0.1.0"
