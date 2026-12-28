// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

import java.math.BigDecimal
import java.math.MathContext
import java.math.RoundingMode
import kotlin.math.abs

/** Evaluates arithmetic with Python's operators and precedence. */
class Calculator private constructor(text: String) {
    private val tokens = TOKEN.findAll(text).map { it.value.trim() }.filter { it.isNotEmpty() }.toList()
    private var next = 0
    private var depth = 0

    private fun peek() = tokens.getOrNull(next)
    private fun accept(vararg options: String) = peek()?.takeIf { it in options }?.also { next++ }
    private fun expect(token: String) {
        accept(token) ?: throw ToolError("cannot evaluate: expected $token")
    }

    private fun sum(): BigDecimal {
        var left = product()
        while (true) {
            left = when (accept("+", "-")) {
                "+" -> left + product()
                "-" -> left - product()
                else -> return left
            }
        }
    }

    private fun product(): BigDecimal {
        var left = unary()
        while (true) {
            val operator = accept("*", "/", "//", "%") ?: return left
            val right = unary()
            if (operator != "*" && right.signum() == 0) throw ToolError("cannot evaluate: division by zero")
            left = when (operator) {
                "*" -> left.multiply(right)
                "/" -> left.divide(right, MathContext.DECIMAL128)
                "//" -> floorDivide(left, right)
                else -> left - floorDivide(left, right) * right
            }
        }
    }

    private fun floorDivide(left: BigDecimal, right: BigDecimal): BigDecimal {
        val (quotient, rest) = left.divideAndRemainder(right)
        return if (rest.signum() != 0 && rest.signum() != right.signum()) quotient - BigDecimal.ONE else quotient
    }

    private fun unary(): BigDecimal {
        if (++depth > 100) throw ToolError("the expression is too deeply nested")
        try {
            return when (accept("+", "-")) {
                "-" -> unary().negate()
                "+" -> unary()
                else -> power()
            }
        } finally {
            depth--
        }
    }

    private fun power(): BigDecimal {
        val base = atom()
        accept("**", "^") ?: return base
        val exponent = unary() // binds to the right, as in 2 ** 3 ** 2
        if (exponent.abs() > BigDecimal(1000) || base.abs() > BigDecimal("1e100")) throw ToolError("numbers are too large")
        val whole = exponent.stripTrailingZeros().scale() <= 0
        if (!whole) return real(Math.pow(base.toDouble(), exponent.toDouble()))
        if (exponent.signum() >= 0) return base.pow(exponent.toInt())
        if (base.signum() == 0) throw ToolError("cannot evaluate: division by zero")
        return BigDecimal.ONE.divide(base.pow(-exponent.toInt()), MathContext.DECIMAL128)
    }

    private fun atom(): BigDecimal {
        val token = peek() ?: throw ToolError("cannot evaluate: the expression is incomplete")
        next++
        if (token == "(") return sum().also { expect(")") }
        if (token[0].isDigit() || token[0] == '.') {
            val exponent = token.lowercase().substringAfter('e', "0").toIntOrNull()
            if (exponent == null || abs(exponent) > 400) throw ToolError("numbers are too large")
            return token.toBigDecimalOrNull() ?: throw ToolError("cannot evaluate: $token")
        }
        CONSTANTS[token]?.let { return real(it) }
        if (accept("(") == null) throw ToolError("only numbers, + - * / // % ** and math functions are allowed")
        val arguments = mutableListOf<BigDecimal>()
        if (accept(")") == null) {
            do arguments += sum() while (accept(",") != null)
            expect(")")
        }
        return function(token, arguments)
    }

    private fun function(name: String, arguments: List<BigDecimal>): BigDecimal {
        val first = arguments.firstOrNull() ?: throw ToolError("$name needs a value")
        val x = first.toDouble()
        val count = arguments.size
        when (name) {
            "min" -> return arguments.min()
            "max" -> return arguments.max()
            "hypot" -> return real(Math.sqrt(arguments.sumOf { it.toDouble() * it.toDouble() }))
            "atan2" -> if (count == 2) return real(Math.atan2(x, arguments[1].toDouble()))
            "log" -> if (count == 2) return real(Math.log(x) / Math.log(arguments[1].toDouble()))
            "round" -> if (count == 2) return first.setScale(arguments[1].toInt().coerceIn(-400, 400), RoundingMode.HALF_EVEN)
        }
        if (count != 1) throw ToolError("$name was given the wrong number of values")
        return when (name) {
            "abs" -> first.abs()
            "round" -> first.setScale(0, RoundingMode.HALF_EVEN)
            "floor" -> first.setScale(0, RoundingMode.FLOOR)
            "ceil" -> first.setScale(0, RoundingMode.CEILING)
            "sqrt" -> real(Math.sqrt(x))
            "sin" -> real(Math.sin(x))
            "cos" -> real(Math.cos(x))
            "tan" -> real(Math.tan(x))
            "asin" -> real(Math.asin(x))
            "acos" -> real(Math.acos(x))
            "atan" -> real(Math.atan(x))
            "log" -> real(Math.log(x))
            "log2" -> real(Math.log(x) / Math.log(2.0))
            "log10" -> real(Math.log10(x))
            "exp" -> real(Math.exp(x))
            "degrees" -> real(Math.toDegrees(x))
            "radians" -> real(Math.toRadians(x))
            else -> throw ToolError("there is no function named $name")
        }
    }

    private fun real(value: Double): BigDecimal =
        if (value.isNaN() || value.isInfinite()) throw ToolError("cannot evaluate: the result is not a number")
        else BigDecimal(value.toString())

    companion object {
        private val TOKEN = Regex("""\s+|(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?|[A-Za-z_]\w*|\*\*|//|.""")
        private val CONSTANTS = mapOf("pi" to Math.PI, "e" to Math.E, "tau" to 2 * Math.PI)

        fun calculate(expression: String): String {
            if (expression.length > 500) throw ToolError("the expression is too long")
            val calculator = Calculator(expression)
            val result = calculator.sum()
            calculator.peek()?.let { throw ToolError("cannot evaluate: unexpected $it") }
            return if (result.signum() == 0) "0" else result.stripTrailingZeros().toPlainString()
        }
    }
}
