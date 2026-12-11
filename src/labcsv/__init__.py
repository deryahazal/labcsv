"""LabCSV: traceable conversion of instrument text exports.

See docs/data-contract.md for the output format and file states.
"""

__version__ = "0.1.2"

# Imported after __version__: the provenance module reads it.
from labcsv.api import NotConvertedError, Result, convert, load_template
from labcsv.convert import Problem, Status
from labcsv.template import Template, TemplateError

__all__ = [
    "NotConvertedError",
    "Problem",
    "Result",
    "Status",
    "Template",
    "TemplateError",
    "__version__",
    "convert",
    "load_template",
]
