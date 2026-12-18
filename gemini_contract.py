"""Compatibility module for the existing local demo and its tests."""
import sys
from backend.src.facilities.agents import gemini_contract as _implementation
sys.modules[__name__] = _implementation
