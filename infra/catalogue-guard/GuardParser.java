import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.Executors;
import org.antlr.v4.runtime.*;
import org.antlr.v4.runtime.tree.*;
import org.neo4j.cypher.internal.parser.v5.Cypher5Lexer;
import org.neo4j.cypher.internal.parser.v5.Cypher5Parser;

/** Syntax service only: the Python policy must admit the complete tree. */
public final class GuardParser {
    static final ObjectMapper JSON = new ObjectMapper();
    static final int MAX_BYTES = 65536;
    static Object node(ParseTree n, String[] names, int depth) {
        if (depth > 512) throw new IllegalArgumentException("tree_depth");
        if (n instanceof TerminalNode t) {
            return Map.of("token", t.getSymbol().getType(), "text", t.getText());
        }
        ParserRuleContext c = (ParserRuleContext)n;
        List<Object> children = new ArrayList<>();
        for (int i=0;i<n.getChildCount();i++) children.add(node(n.getChild(i),names,depth+1));
        return Map.of("rule",names[c.getRuleIndex()],"children",children);
    }
    static Map<String,Object> parse(String source) {
        List<String> errors = new ArrayList<>();
        BaseErrorListener listener = new BaseErrorListener() {
            @Override public void syntaxError(Recognizer<?,?> r,Object symbol,int line,int pos,String msg,RecognitionException e) {
                errors.add("syntax:"+line+":"+pos);
            }
        };
        var lexer = new Cypher5Lexer(CharStreams.fromString(source));
        lexer.removeErrorListeners(); lexer.addErrorListener(listener);
        var tokens = new CommonTokenStream(lexer);
        var parser = new Cypher5Parser(tokens);
        parser.removeErrorListeners(); parser.addErrorListener(listener);
        var tree = parser.statements();
        tokens.fill();
        if (!errors.isEmpty() || tree.statement().size()!=1) throw new IllegalArgumentException("syntax_or_statement_count");
        List<Map<String,Object>> output = new ArrayList<>();
        List<String> printed = new ArrayList<>();
        for (Token t:tokens.getTokens()) {
            if (t.getType()==Token.EOF || t.getChannel()!=Token.DEFAULT_CHANNEL) continue;
            output.add(Map.of("kind",lexer.getVocabulary().getSymbolicName(t.getType()),"text",t.getText()));
            if (!t.getText().equals(";")) printed.add(t.getText());
        }
        return Map.of("grammar_version","5.26.29","canonical",String.join(" ",printed),
                      "tokens",output,"tree",node(tree,parser.getRuleNames(),0));
    }
    public static void main(String[] args) throws Exception {
        int port = Integer.parseInt(System.getenv().getOrDefault("PORT","8091"));
        HttpServer server = HttpServer.create(new InetSocketAddress("0.0.0.0",port),16);
        server.setExecutor(Executors.newFixedThreadPool(2));
        server.createContext("/parse", exchange -> {
            int status=200; byte[] output;
            try {
                if (!exchange.getRequestMethod().equals("POST")) throw new IllegalArgumentException("method");
                byte[] body=exchange.getRequestBody().readNBytes(MAX_BYTES+1);
                if (body.length>MAX_BYTES) throw new IllegalArgumentException("size");
                var request=JSON.readTree(body);
                if (!request.path("query").isTextual()) throw new IllegalArgumentException("query_required");
                output=JSON.writeValueAsBytes(parse(request.get("query").textValue()));
            } catch (Exception | StackOverflowError error) {
                status=400;
                String category = error instanceof IllegalArgumentException && Set.of("tree_depth","syntax_or_statement_count","method","size","query_required").contains(error.getMessage()) ? error.getMessage() : "parse_rejected";
                output=JSON.writeValueAsBytes(Map.of("error",category));
            }
            exchange.getResponseHeaders().set("Content-Type","application/json");
            exchange.sendResponseHeaders(status,output.length);
            try (var stream=exchange.getResponseBody()) { stream.write(output); }
        });
        server.start();
        System.out.println("Cypher 5.26.29 syntax service ready");
    }
}
