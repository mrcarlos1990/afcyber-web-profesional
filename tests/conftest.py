"""Fija el entorno de pruebas antes de que cualquier archivo importe la aplicación.

Sin esto, una prueba que importe «app» primero abriría la base local de instance/ y la vaciaría.
"""
import test_app  # noqa: F401
