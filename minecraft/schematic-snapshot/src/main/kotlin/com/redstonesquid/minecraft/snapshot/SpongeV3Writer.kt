package com.redstonesquid.minecraft.snapshot

import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.io.OutputStream
import java.util.zip.GZIPOutputStream

/** Deterministic, write-only encoder for the Sponge Schematic v3 format. */
public object SpongeV3Writer {
    public fun write(snapshot: SchematicSnapshot): ByteArray {
        val output = ByteArrayOutputStream()
        write(snapshot, output)
        return output.toByteArray()
    }

    /** Writes and flushes one gzip member without closing [output]. Keep the snapshot unchanged until return. */
    public fun write(snapshot: SchematicSnapshot, output: OutputStream) {
        val root = buildRoot(snapshot)
        // Closing gzip releases its deflater even on failure. The caller owns the destination.
        val destination = object : OutputStream() {
            override fun write(b: Int) = output.write(b)
            override fun write(b: ByteArray, off: Int, len: Int) = output.write(b, off, len)
            override fun flush() = output.flush()
        }
        GZIPOutputStream(destination, DEFAULT_BUFFER_SIZE).use { gzip ->
            NbtWriter(DataOutputStream(gzip)).writeRoot(root)
        }
        output.flush()
    }

    private fun buildRoot(snapshot: SchematicSnapshot): NbtCompound {
        // Stable palette indices make output independent of map iteration and first block occurrence.
        val paletteNames = snapshot.blocks.mapTo(mutableSetOf(), BlockStateSnapshot::canonicalName).sorted()
        val palette = paletteNames.withIndex().associate { (index, name) -> name to NbtInt(index) }
        val blockData = encodeBlocks(snapshot.blocks, palette)

        val blocks = NbtCompound.of(
            "Palette" to NbtCompound.of(palette),
            "Data" to NbtByteArray(blockData),
            "BlockEntities" to NbtList.of(
                snapshot.blockEntities.sortedWith(blockEntityComparator).map(::encodeBlockEntity),
            ),
        )
        val schematic = NbtCompound.of(
            "Version" to NbtInt(SPONGE_VERSION),
            "DataVersion" to NbtInt(snapshot.dataVersion),
            "Metadata" to encodeMetadata(snapshot.metadata),
            "Width" to NbtShort(snapshot.dimensions.width.toShort()),
            "Height" to NbtShort(snapshot.dimensions.height.toShort()),
            "Length" to NbtShort(snapshot.dimensions.length.toShort()),
            "Offset" to NbtIntArray(intArrayOf(snapshot.offset.x, snapshot.offset.y, snapshot.offset.z)),
            "Blocks" to blocks,
            "Entities" to NbtList.of(snapshot.entities.sortedWith(entityComparator).map(::encodeEntity)),
        )
        return NbtCompound.of("Schematic" to schematic)
    }

    private fun encodeMetadata(metadata: SnapshotMetadata): NbtCompound {
        val redstoneSquid = NbtCompound.of(
            "CaptureCompleteness" to NbtString(metadata.completeness.protocolValue),
        )
        val fields = buildMap<String, NbtValue> {
            metadata.name?.let { put("Name", NbtString(it)) }
            put("RedstoneSquid", redstoneSquid)
        }
        return NbtCompound.of(fields)
    }

    private fun encodeBlockEntity(blockEntity: BlockEntitySnapshot): NbtValue {
        val fields = buildMap<String, NbtValue> {
            put("Pos", NbtIntArray(intArrayOf(blockEntity.position.x, blockEntity.position.y, blockEntity.position.z)))
            put("Id", NbtString(blockEntity.id.value))
            if (!blockEntity.data.isEmpty) {
                put("Data", blockEntity.data)
            }
        }
        return NbtCompound.of(fields)
    }

    private fun encodeEntity(entity: EntitySnapshot): NbtValue {
        val fields = buildMap<String, NbtValue> {
            put(
                "Pos",
                NbtList.of(
                    listOf(NbtDouble(entity.position.x), NbtDouble(entity.position.y), NbtDouble(entity.position.z)),
                ),
            )
            put("Id", NbtString(entity.id.value))
            if (!entity.data.isEmpty) {
                put("Data", entity.data)
            }
        }
        return NbtCompound.of(fields)
    }

    private fun encodeBlocks(blocks: List<BlockStateSnapshot>, palette: Map<String, NbtInt>): ByteArray {
        val output = ByteArrayOutputStream(blocks.size)
        for (block in blocks) {
            var value = palette.getValue(block.canonicalName).value
            do {
                var byte = value and 0x7F
                value = value ushr 7
                if (value != 0) {
                    byte = byte or 0x80
                }
                output.write(byte)
            } while (value != 0)
        }
        return output.toByteArray()
    }

    private val blockEntityComparator = compareBy<BlockEntitySnapshot>(
        { it.position.y },
        { it.position.z },
        { it.position.x },
        { it.id.value },
    )
    private val entityComparator = compareBy<EntitySnapshot>(
        { it.position.y },
        { it.position.z },
        { it.position.x },
        { it.id.value },
    )

    private const val SPONGE_VERSION = 3
}

private class NbtWriter(private val output: DataOutputStream) {
    fun writeRoot(root: NbtCompound) {
        output.writeByte(NbtType.COMPOUND.id)
        output.writeUTF("")
        writePayload(root)
    }

    private fun writeNamed(name: String, value: NbtValue) {
        require(value.type != NbtType.END) { "named TAG_End is invalid" }
        output.writeByte(value.type.id)
        output.writeUTF(name)
        writePayload(value)
    }

    private fun writePayload(value: NbtValue) {
        when (value) {
            is NbtByte -> output.writeByte(value.value.toInt())
            is NbtShort -> output.writeShort(value.value.toInt())
            is NbtInt -> output.writeInt(value.value)
            is NbtLong -> output.writeLong(value.value)
            is NbtFloat -> output.writeFloat(value.value)
            is NbtDouble -> output.writeDouble(value.value)
            is NbtByteArray -> {
                output.writeInt(value.value.size)
                output.write(value.value)
            }

            is NbtString -> output.writeUTF(value.value)
            is NbtList -> {
                output.writeByte(value.elementType.id)
                output.writeInt(value.values.size)
                value.values.forEach(::writePayload)
            }

            is NbtCompound -> {
                value.values.forEach(::writeNamed)
                output.writeByte(NbtType.END.id)
            }

            is NbtIntArray -> {
                output.writeInt(value.value.size)
                value.value.forEach(output::writeInt)
            }

            is NbtLongArray -> {
                output.writeInt(value.value.size)
                value.value.forEach(output::writeLong)
            }
        }
    }
}
