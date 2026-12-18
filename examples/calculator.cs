using System;

namespace JudeccaDemo;

public enum Op {
    Add = 1,
    Sub = 2,
    Mul = 3
}

public class Calculator {
    public static int Square(int x) => x * x;

    public static int Eval(int op, int a, int b) {
        switch (op) {
            case 1:
                return a + b;
            case 2:
                return a - b;
            case 3:
                return a * b;
            default:
                return 0;
        }
    }

    public static int Main(string[] args) {
        // Eval(Mul=3, 6, 7) = 42, Square(4) = 16 -> 58
        int res = Eval(3, 6, 7) + Square(4);
        Console.WriteLine(res);
        return res;
    }
}
