#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .local
curl --fail --location --retry 2 \
  'https://huggingface.co/datasets/shawhin/HDFS_v1_blocks/resolve/289e18b1e4b45eae891d24b2d0f2c021a4e4d6c9/data/dev-00000-of-00001.parquet?download=true' \
  -o .local/hdfs-dev.parquet
printf '%s\n' '6df4b8cc5ac8444edd89afb8065ce0b3b069cc98b173d9c0211f3336d59cb731  .local/hdfs-dev.parquet' | shasum -a 256 -c
base='https://raw.githubusercontent.com/logpai/loghub/dd61d0952749ee7963bde24220d1be5ede023033/HDFS'
curl --fail --location --retry 2 "$base/HDFS_2k.log" -o .local/HDFS_2k.log
curl --fail --location --retry 2 "$base/HDFS_2k.log_structured.csv" -o .local/HDFS_2k.log_structured.csv
printf '%s\n' \
  '7c967000980c086ed55fa6544ba4f05fe66d44622795e890c68caf8bbb635035  .local/HDFS_2k.log' \
  '729df59774e3dde934044028546d2a55d5e3d4370b9d12fcebbe4c087b2bf7b4  .local/HDFS_2k.log_structured.csv' | shasum -a 256 -c
curl --fail --location --retry 2 \
  'https://raw.githubusercontent.com/logpai/loghub/dd61d0952749ee7963bde24220d1be5ede023033/BGL/BGL_2k.log' \
  -o .local/BGL_2k.log
printf '%s\n' '2a819ea540909db682005c9cf948387a40729b5c2e9f19d430e29ce704825496  .local/BGL_2k.log' | shasum -a 256 -c
curl --fail --location --retry 2 'https://zenodo.org/records/8196385/files/Hadoop.zip?download=1' -o .local/Hadoop.zip
printf '%s\n' '79e63c6521e90ae164754a29d13e04e0c6c5e782490a7fe1e2b124f4f5737ced  .local/Hadoop.zip' | shasum -a 256 -c
curl --fail --location --retry 2 'https://zenodo.org/records/8196385/files/OpenStack.tar.gz?download=1' -o .local/OpenStack.tar.gz
printf '%s\n' '87c98c5ed03262e05cdb7a6f3717033df76d88fda0f7d2db23bd9fa4200f1879  .local/OpenStack.tar.gz' | shasum -a 256 -c
