"""Compatibility module for the existing local demo and its tests."""
import sys
from backend.src.facilities.api import application as _implementation
sys.modules[__name__] = _implementation
