# -*- coding: utf-8 -*-
"""Pruebas del cifrado de respaldos externos (y de la subida a S3 si 'moto' está instalado)."""
import os

import pytest

import respaldo_externo as RX


def test_cifrado_ida_y_vuelta(tmp_path):
    datos = os.urandom(9 * 1024 * 1024 + 123)   # varios bloques
    a, b, c = tmp_path / "a.bin", tmp_path / "a.enc", tmp_path / "a.out"
    a.write_bytes(datos)
    RX.cifrar_archivo(a, b, "frase-de-prueba-larga")
    assert datos[:64] not in b.read_bytes()
    RX.descifrar_archivo(b, c, "frase-de-prueba-larga")
    assert c.read_bytes() == datos


def test_frase_incorrecta_y_truncado(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "a.enc"
    a.write_bytes(b"moon" * 1000)
    RX.cifrar_archivo(a, b, "frase-de-prueba-larga")
    with pytest.raises(ValueError):
        RX.descifrar_bytes(b.read_bytes(), "otra-frase-distinta")
    with pytest.raises(ValueError):
        RX.descifrar_bytes(b.read_bytes()[:-50], "frase-de-prueba-larga")


def test_respaldo_s3_simulado(base, monkeypatch):
    moto = pytest.importorskip("moto")
    import boto3
    monkeypatch.setenv("BACKUP_S3_BUCKET", "moon-pruebas")
    monkeypatch.setenv("BACKUP_S3_ACCESS_KEY", "x")
    monkeypatch.setenv("BACKUP_S3_SECRET_KEY", "y")
    monkeypatch.setenv("BACKUP_CLAVE_CIFRADO", "frase-de-prueba-larga")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="moon-pruebas")
        r = RX.ejecutar_respaldo("PRUEBA")
        assert r["ok"], r["mensaje"]
        copias = RX.listar_copias_remotas()
        assert copias
        plano = RX.descifrar_bytes(RX.descargar_copia(copias[0]["archivo"]), "frase-de-prueba-larga")
        assert plano.startswith(b"SQLite format 3")
